# Hướng dẫn deploy AI Anomaly Detection lên AWS

Tài liệu này deploy khối **AI Detection & Alert** của SecureLearn lên tài khoản AWS **572805506601**. Đây là tài khoản chứa backend, Cognito, S3 video và bảng `AccessLog`.

## Luồng hoạt động

1. Backend ghi mỗi request phát video vào bảng DynamoDB `AccessLog`.
2. Bản ghi INSERT mới đi vào **DynamoDB Stream** và kích hoạt Lambda `securelearn-anomaly-detection` gần như ngay lập tức.
3. **EventBridge** gọi Lambda mỗi 5 phút để **dự phòng**.
4. Lambda tải model Isolation Forest từ **S3**, tính 12 đặc trưng cho từng user và chấm điểm.
5. Khi phát hiện bất thường, Lambda ghi vào bảng **`AnomalyAlert`** và gửi email qua **SNS**. Log của Lambda ghi vào **CloudWatch**.

Region dùng xuyên suốt: `ap-southeast-1` (Singapore).

---

## Hiện trạng trước khi deploy

| Thành phần | Trước khi deploy | Sau khi deploy |
|---|---|---|
| Lambda `securelearn-anomaly-detection` | Image `v1`, đọc model từ Cloudflare R2 | Image `v3`, đọc model từ S3 |
| Trigger | Chỉ có EventBridge 5 phút | DynamoDB Stream (chính) + EventBridge 5 phút (dự phòng) |
| Bucket model | Chưa có | `securelearn-models-572805506601` |
| Bảng `AccessLog` | Khóa `userEmail` + `logId`, GSI `LogInADay`, chưa bật stream | Thêm GSI `byUserTime`, bật stream. **Không xóa dữ liệu** |
| Bảng `AnomalyAlert` | `userId` + `alertTime` | Giữ nguyên |
| SNS `securelearn-anomaly-alerts` | Đã có 1 email nhận | Thêm email của người deploy |
| Rule EventBridge `securelearn-anomaly-every-5min` | Đã có | Giữ nguyên |

Image `v1` cũ vẫn nằm trên ECR, nên quay lại bản cũ được bất cứ lúc nào (xem mục **Quay lại bản cũ**).

---

## Chuẩn bị

### Phần mềm

- **AWS CLI v2**
- **Docker Desktop**, phải đang chạy
- **PowerShell**, không dùng Command Prompt (cmd)
  - Dấu nhắc lệnh phải là `PS D:\...>`.
  - Nếu đang ở cmd (`D:\...>`), gõ `powershell` rồi Enter để chuyển.

### Thư mục code

Thư mục `anomaly-lambda` (giải nén từ `anomaly-lambda.zip`) phải có đủ các file:

| File | Dùng để |
|---|---|
| `handler.py`, `Dockerfile`, `requirements.txt` | Build container image cho Lambda |
| `lambda-env.json` | Biến môi trường của Lambda |
| `lambda-policy.json` | Quyền IAM của Lambda |
| `filter-criteria.json` | Bộ lọc stream: chỉ nhận INSERT của log phát video |
| `isolation_forest_securelearn_v1.pkl` | File model. Đây là file duy nhất được upload lên S3 |
| `seed_test_logs.py` | Bơm log giả lập để test (không bắt buộc) |

> Model phải là `isolation_forest_securelearn_v1.pkl`: một file, 12 đặc trưng, không dùng scaler. **Không dùng** bộ `isolation_forest.joblib` + `scaler.joblib` + `feature_cols.json` của thiết kế cũ.

### Profile AWS CLI

Deploy bằng IAM user **`vhoang`**, dùng quyền trực tiếp của user này. Profile `vhoang` **không được** có dòng `role_arn`, vì user này không được phép assume `AdminRole`.

Tạo profile (chỉ làm một lần):

```powershell
aws configure --profile vhoang
```

Sau đó nhập lần lượt:

- Access Key ID và Secret Access Key của user `vhoang`. **Không gửi key cho ai, không dán lên chat.**
- Region: `ap-southeast-1`.
- Output: `json`.

Kiểm tra:

```powershell
$env:AWS_PROFILE = "vhoang"
aws sts get-caller-identity --query "[Account,Arn]" --output text
```

Kết quả phải là `572805506601    arn:aws:iam::572805506601:user/vhoang`.

> Biến `$env:AWS_PROFILE` và các biến `$REGION`, `$FUNC`… chỉ tồn tại trong cửa sổ PowerShell đang mở. Nếu đóng cửa sổ, phải chạy lại **Bước 0**.

---

## Bước 0: Đặt biến và sửa file cấu hình

> **Mở PowerShell ngay trong thư mục `anomaly-lambda`** (không phụ thuộc máy ai, ổ đĩa nào):
> mở thư mục `anomaly-lambda` bằng File Explorer, bấm vào thanh địa chỉ, gõ `powershell` rồi Enter.
> Dấu nhắc sẽ là `PS ...\anomaly-lambda>`. Mọi lệnh dưới dùng đường dẫn tương đối nên phải đứng ở đây.

```powershell
# Kiểm tra đang đứng đúng thư mục (phải liệt kê được 2 file này)
Get-ChildItem handler.py, lambda-env.json
$env:AWS_PROFILE = "vhoang"
$REGION  = "ap-southeast-1"
$ACCOUNT = aws sts get-caller-identity --query Account --output text
$REPO    = "securelearn-anomaly"
$IMAGE   = "$ACCOUNT.dkr.ecr.$REGION.amazonaws.com/${REPO}:v3"
$FUNC    = "securelearn-anomaly-detection"
$ROLE    = "securelearn-anomaly-lambda-role"
$BUCKET  = "securelearn-models-$ACCOUNT"
echo $ACCOUNT   # phải là 572805506601

foreach ($f in "lambda-policy.json", "lambda-env.json") {
  (Get-Content $f -Raw) -replace "603283648821|ACCOUNT_ID", $ACCOUNT | Set-Content $f -NoNewline
}
(Get-Content lambda-env.json -Raw) -replace '"LOG_TIMEZONE": "[^"]*"', '"LOG_TIMEZONE": "UTC"' | Set-Content lambda-env.json -NoNewline
(Get-Content seed_test_logs.py -Raw) -replace 'LOG_TIMEZONE = "[^"]*"', 'LOG_TIMEZONE = "UTC"' | Set-Content seed_test_logs.py -NoNewline

Select-String -Path lambda-env.json -Pattern "MODEL_BUCKET|LOG_TIMEZONE|SNS_TOPIC"
Test-Path .\isolation_forest_securelearn_v1.pkl
```

Kết quả đúng:

- `MODEL_BUCKET` là `securelearn-models-572805506601`.
- `LOG_TIMEZONE` là `UTC`.
- `SNS_TOPIC_ARN` có chứa `572805506601`.
- Dòng cuối là `True`.

> **Vì sao `LOG_TIMEZONE = UTC`:** backend ghi `accessedTime` theo giờ UTC, không kèm múi giờ. Ví dụ, log lúc 07:42 giờ Việt Nam được ghi thành `2026-11-25T00:42:21.731328970`. Nếu đặt sai múi giờ, Lambda sẽ tìm sai khung 5 phút và không thấy log nào.

---

## Bước 1: Tạo bucket S3 và upload model

```powershell
aws s3 mb "s3://$BUCKET" --region $REGION
aws s3api put-public-access-block --bucket $BUCKET `
  --public-access-block-configuration "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
aws s3 cp .\isolation_forest_securelearn_v1.pkl "s3://$BUCKET/models/isolation_forest_securelearn_v1.pkl"
aws s3 ls "s3://$BUCKET/models/"
```

- Lệnh cuối phải liệt kê được file `.pkl`.
- Đường dẫn bắt buộc là `models/...`, vì IAM policy chỉ cho Lambda đọc trong thư mục này.
- Bucket tách riêng khỏi bucket video, chặn mọi truy cập public và được mã hóa SSE-S3 (mặc định).

---

## Bước 2: Thêm GSI `byUserTime` và bật stream cho `AccessLog`

Bảng `AccessLog` đang chứa log thật nên **không được xóa hay tạo lại**. Chỉ thêm GSI và bật stream.

| Thành phần của `AccessLog` | Dùng bởi |
|---|---|
| Khóa chính `userEmail` + `logId` | Backend |
| GSI `LogInADay` (`actionType` + `accessedTime`) | Backend, và Lambda khi chạy theo lịch |
| GSI `byUserTime` (`userEmail` + `accessedTime`) | Lambda khi chạy theo stream |
| Stream `NEW_IMAGE` | Kích hoạt Lambda |

DynamoDB chỉ cho cập nhật bảng một việc một lúc. Vì vậy phải chờ GSI tạo xong rồi mới bật stream.

```powershell
@'
[{"Create":{"IndexName":"byUserTime","KeySchema":[{"AttributeName":"userEmail","KeyType":"HASH"},{"AttributeName":"accessedTime","KeyType":"RANGE"}],"Projection":{"ProjectionType":"ALL"}}}]
'@ | Set-Content byusertime-gsi.json -Encoding ascii

aws dynamodb update-table --table-name AccessLog --region $REGION `
  --attribute-definitions AttributeName=userEmail,AttributeType=S AttributeName=accessedTime,AttributeType=S `
  --global-secondary-index-updates file://byusertime-gsi.json --query "TableDescription.TableStatus"

# Chờ GSI tạo xong (thường 1–5 phút)
do {
  Start-Sleep -Seconds 15
  $st = aws dynamodb describe-table --table-name AccessLog --region $REGION `
    --query "Table.GlobalSecondaryIndexes[?IndexName=='byUserTime'].IndexStatus | [0]" --output text
  "byUserTime: $st"
} while ($st -ne "ACTIVE")

aws dynamodb update-table --table-name AccessLog --region $REGION `
  --stream-specification StreamEnabled=true,StreamViewType=NEW_IMAGE --query "TableDescription.StreamSpecification"
```

Kết quả đúng:

- Vòng lặp in `byUserTime: CREATING` vài lần rồi dừng ở `byUserTime: ACTIVE`.
- Lệnh cuối in ra `"StreamEnabled": true`.

Kiểm tra lại toàn bộ bảng:

```powershell
aws dynamodb describe-table --table-name AccessLog --region $REGION `
  --query "{Keys:Table.KeySchema[].AttributeName, GSI:Table.GlobalSecondaryIndexes[].[IndexName,IndexStatus], Stream:Table.StreamSpecification.StreamEnabled, Items:Table.ItemCount}"
```

> **Không bật stream trên bảng `AnomalyAlert`.** Lambda ghi vào bảng này, nên nếu bảng này cũng kích hoạt Lambda thì sẽ thành vòng lặp.

---

## Bước 3: Cập nhật quyền cho role của Lambda

```powershell
aws iam put-role-policy --role-name $ROLE --policy-name securelearn-anomaly-access `
  --policy-document file://lambda-policy.json
```

Lệnh này thêm (hoặc ghi đè) policy `securelearn-anomaly-access`. Lambda chỉ được cấp đúng các quyền cần thiết (Least Privilege):

- `s3:GetObject` trong thư mục `models/` của bucket model.
- Query hai GSI `LogInADay` và `byUserTime` của `AccessLog`.
- Đọc stream của `AccessLog`.
- Query và `PutItem` vào bảng `AnomalyAlert`.
- `sns:Publish` vào topic `securelearn-anomaly-alerts`.

---

## Bước 4: Build image `v3` và cập nhật Lambda

Bật Docker Desktop trước khi chạy.

```powershell
aws ecr get-login-password --region $REGION | docker login --username AWS --password-stdin "$ACCOUNT.dkr.ecr.$REGION.amazonaws.com"
docker buildx build --platform linux/amd64 --provenance=false --sbom=false -t $IMAGE --push .

aws lambda update-function-code --function-name $FUNC --image-uri $IMAGE --region $REGION --query "LastUpdateStatus"
aws lambda wait function-updated-v2 --function-name $FUNC --region $REGION

aws lambda update-function-configuration --function-name $FUNC `
  --environment file://lambda-env.json --region $REGION --query "LastUpdateStatus"
aws lambda wait function-updated-v2 --function-name $FUNC --region $REGION

aws lambda get-function --function-name $FUNC --region $REGION `
  --query "{Image:Code.ImageUri, Status:Configuration.LastUpdateStatus, Bucket:Configuration.Environment.Variables.MODEL_BUCKET, TZ:Configuration.Environment.Variables.LOG_TIMEZONE}"
```

Kết quả đúng:

- `Image` kết thúc bằng `:v3`.
- `Status` là `Successful`.
- `Bucket` là `securelearn-models-572805506601`.
- `TZ` là `UTC`.

Lưu ý khi chạy:

- Bắt buộc có `--provenance=false --sbom=false`. Nếu thiếu, Lambda từ chối image với lỗi "image manifest is not supported".
- Bắt buộc có lệnh `wait` giữa hai lần cập nhật. Nếu thiếu, lệnh sau sẽ báo `ResourceConflictException`.
- Cập nhật code xong thì phải cập nhật biến môi trường **ngay sau đó**. Ở giữa hai lệnh, code mới chưa có `MODEL_BUCKET` nên có thể báo lỗi vài giây.

---

## Bước 5: Nối DynamoDB Stream với Lambda

```powershell
$STREAM_ARN = aws dynamodb describe-table --table-name AccessLog --region $REGION --query "Table.LatestStreamArn" --output text
echo $STREAM_ARN

aws lambda create-event-source-mapping --function-name $FUNC --event-source-arn $STREAM_ARN `
  --starting-position LATEST --batch-size 100 --maximum-batching-window-in-seconds 30 `
  --maximum-retry-attempts 2 --maximum-record-age-in-seconds 3600 `
  --filter-criteria file://filter-criteria.json --region $REGION --query "State"
```

Chờ khoảng 1 phút, rồi kiểm tra:

```powershell
aws lambda list-event-source-mappings --function-name $FUNC --region $REGION `
  --query "EventSourceMappings[].[UUID,State,EventSourceArn]" --output table
```

Phải có đúng **một** mapping `Enabled`, với ARN trùng `$STREAM_ARN`.

Cách mapping hoạt động:

- `filter-criteria.json` chỉ cho Lambda nhận INSERT của log phát video (`PLAYBACK`, `MANIFEST_REQUEST`, `KEY_REQUEST`, `SEGMENT_REQUEST`), bỏ qua log đăng nhập và quản trị.
- Lambda nhận theo lô, tối đa 100 bản ghi hoặc 30 giây. Với mỗi lô, Lambda chỉ query log 5 phút gần nhất của các user có trong lô, không quét toàn bảng.
- Lambda thử lại tối đa 2 lần và bỏ qua bản ghi cũ hơn 1 giờ. User bị bỏ sót vẫn được EventBridge quét lại.

---

## Bước 6: Thêm email nhận cảnh báo

```powershell
aws sns subscribe --topic-arn "arn:aws:sns:${REGION}:${ACCOUNT}:securelearn-anomaly-alerts" `
  --protocol email --notification-endpoint "vanviethoang2000@gmail.com" --region $REGION
```

Mở hộp thư và bấm **Confirm subscription**. Email đã đăng ký trước đó vẫn được giữ nguyên.

Xem danh sách email đang nhận cảnh báo:

```powershell
aws sns list-subscriptions-by-topic --topic-arn "arn:aws:sns:${REGION}:${ACCOUNT}:securelearn-anomaly-alerts" `
  --region $REGION --query "Subscriptions[].[Endpoint,SubscriptionArn]" --output table
```

Nếu cột thứ hai là `PendingConfirmation`, email đó chưa bấm xác nhận.

---

## Bước 7: Kiểm tra EventBridge dự phòng

Rule `securelearn-anomaly-every-5min` đã có sẵn và trỏ vào Lambda này. Chỉ cần xác nhận:

```powershell
aws events list-targets-by-rule --rule securelearn-anomaly-every-5min --region $REGION --query "Targets[].Arn"
```

- Lịch chạy giữ ở 5 phút, bằng `LOOKBACK_MINUTES`, để không bỏ sót log khi stream lỗi.
- Nếu stream và lịch chạy cùng thấy một user, `DEDUP_MINUTES` (30 phút) sẽ chặn gửi trùng email.

---

## Bước 8: Test

### 8.1. Xem video bình thường trên web

1. Đăng nhập web bằng tài khoản học viên, xem video khoảng **2–3 phút** liên tục.
2. Xem log của Lambda:
   ```powershell
   aws logs tail /aws/lambda/$FUNC --since 5m --region $REGION
   ```

Kết quả đúng:

- Có dòng `Loaded model models/isolation_forest_securelearn_v1.pkl with 12 features`.
- Có dòng `[stream] 1 users, fetched N log items`, với N lớn hơn 0.
- Email của tài khoản học viên có điểm **lớn hơn 0**, tức là bình thường.
- **Không** có email cảnh báo.
- Không còn lỗi `R2_SECRET_ID` hay `SecretString`.

Nếu có `[stream]` nhưng không có dòng điểm, user chưa đủ 10 request trong 5 phút. Xem lâu hơn rồi kiểm tra lại.

### 8.2. Kiểm tra luồng dự phòng

Đợi khoảng 5 phút, rồi chạy:

```powershell
aws logs tail /aws/lambda/$FUNC --since 6m --region $REGION --filter-pattern "schedule"
```

Phải có dòng `[schedule] Fetched ... log items from last 5 minutes`.

### 8.3. Test phát hiện bất thường (không bắt buộc)

Script `seed_test_logs.py` ghi log giả lập của 3 user vào bảng `AccessLog` thật. Các email có dạng `seed-...@securelearn.test` nên dễ phân biệt với log thật.

```powershell
pip install boto3   # nếu chưa có
python seed_test_logs.py
Start-Sleep -Seconds 60
aws logs tail /aws/lambda/$FUNC --since 2m --region $REGION
```

| User | Hành vi | Kết quả mong đợi |
|---|---|---|
| `seed-normal-001@securelearn.test` | Xem bình thường, khoảng 3,9 giây/chunk | Không báo |
| `seed-crawler-002@securelearn.test` | Tải dồn dập, khoảng 50 ms/chunk | **Báo bất thường**: điểm dưới 0, có email cảnh báo |
| `seed-sharing-003@securelearn.test` | 8 IP, 6 thiết bị | Không báo (model v1 chưa học được kiểu này) |

Xóa log giả lập sau khi test xong:

```powershell
$items = aws dynamodb scan --table-name AccessLog --region $REGION `
  --filter-expression "begins_with(userEmail, :s)" `
  --expression-attribute-values '{\":s\":{\"S\":\"seed-\"}}' `
  --projection-expression "userEmail, logId" --output json | ConvertFrom-Json
foreach ($it in $items.Items) {
  $key = @{ userEmail = @{ S = $it.userEmail.S }; logId = @{ S = $it.logId.S } } | ConvertTo-Json -Compress
  $key | Set-Content "$env:TEMP\k.json" -Encoding ascii
  aws dynamodb delete-item --table-name AccessLog --region $REGION --key "file://$env:TEMP\k.json"
}
"Da xoa $($items.Items.Count) log gia lap"
```

---

## Định dạng log backend ghi vào AccessLog

Lambda đọc đúng các trường mà `LogInterceptor` / `LogService` của backend ghi, rồi tự chuyển về dạng model đã học. Backend không cần sửa gì.

| Trường backend | Ví dụ | Lambda dùng thành |
|---|---|---|
| `userEmail` | `student@gmail.com` | Khóa nhóm theo người dùng |
| `logId` | `VID3f2a...` | (sort key, không dùng) |
| `accessedTime` | `2026-11-25T00:42:21.731328970` | Thời điểm request, theo giờ UTC |
| `actionType` | `SEGMENT_REQUEST` / `MANIFEST_REQUEST` / `KEY_REQUEST` / `PLAYBACK` | `SEGMENT_REQUEST` thành `CHUNK`, `MANIFEST_REQUEST` thành `MANIFEST`. `PLAYBACK` và `KEY_REQUEST` thành công thì bỏ qua |
| `statusCode` | `200`, `403` | Từ 400 trở lên thành `ERROR` |
| `segmentCount` | `42` | Số thứ tự segment |
| `totalSegments` | (backend chưa ghi) | Tạm dùng `DEFAULT_TOTAL_CHUNKS = 600` |
| `ipAddress` | `14.161.20.5` | Đếm số IP |
| `device_fingerprint` | `5185d247...` | Đếm số thiết bị. Giá trị `unknown` không được tính |

---

## Cập nhật khi có model hoặc code mới

**Model mới** (ví dụ v2):

1. Upload model lên S3:
   ```powershell
   aws s3 cp .\isolation_forest_securelearn_v2.pkl "s3://$BUCKET/models/isolation_forest_securelearn_v2.pkl"
   ```
2. Sửa `MODEL_KEY` trong `lambda-env.json`.
3. Cập nhật cấu hình Lambda:
   ```powershell
   aws lambda update-function-configuration --function-name $FUNC --environment file://lambda-env.json --region $REGION
   ```

Nếu model mới được train bằng phiên bản scikit-learn khác 1.9.1, sửa thêm `requirements.txt` và build lại image.

**Sửa `handler.py`:**

1. Đổi tag trong `$IMAGE` (ví dụ `:v4`).
2. Build lại và cập nhật code:
   ```powershell
   docker buildx build --platform linux/amd64 --provenance=false --sbom=false -t $IMAGE --push .
   aws lambda update-function-code --function-name $FUNC --image-uri $IMAGE --region $REGION
   ```

---

## Quay lại bản cũ

Image `v1` (bản R2) vẫn còn trên ECR. Để quay lại:

```powershell
$ESM = aws lambda list-event-source-mappings --function-name $FUNC --region $REGION --query "EventSourceMappings[0].UUID" --output text
aws lambda delete-event-source-mapping --uuid $ESM --region $REGION

aws lambda update-function-code --function-name $FUNC `
  --image-uri "$ACCOUNT.dkr.ecr.$REGION.amazonaws.com/${REPO}:v1" --region $REGION
```

Sau đó đặt lại biến môi trường cũ: `R2_SECRET_ID`, `R2_BUCKET`, `ACCESS_LOG_INDEX`.

---

## Xử lý sự cố

| Hiện tượng | Nguyên nhân | Cách xử lý |
|---|---|---|
| `'$REGION' is not recognized as an internal or external command` | Đang ở cmd, không phải PowerShell | Gõ `powershell` rồi Enter |
| Biến trống, lệnh báo thiếu tham số | Đã đóng cửa sổ PowerShell | Chạy lại Bước 0 |
| `not authorized to perform: sts:AssumeRole on ... AdminRole` | Profile còn dòng `role_arn` | Dùng profile `vhoang` chỉ chứa key, không có `role_arn` |
| Mọi lệnh báo thiếu quyền | Quên `$env:AWS_PROFILE = "vhoang"`, nên lệnh chạy trên tài khoản khác | Đặt lại profile, kiểm tra bằng `aws sts get-caller-identity` |
| `Unknown options: ư33` (hoặc ký tự lạ ở cuối lệnh) | Bộ gõ tiếng Việt chèn thêm ký tự | Tắt Unikey/EVKey trước khi gõ lệnh |
| `Unable to load paramfile file://...json` | Không đứng ở thư mục `anomaly-lambda`, hoặc thiếu file | `cd` vào `anomaly-lambda` và kiểm tra bằng `Test-Path` |
| Log Lambda báo `Thiếu biến môi trường ...` kèm chữ `SecretString` | Lambda vẫn chạy image `v1` | Kiểm tra `Code.ImageUri`, rồi làm lại Bước 4 |
| `MODEL_BUCKET` ra `null` | `update-function-configuration` chưa chạy thành công | Chạy lại phần cập nhật biến môi trường ở Bước 4, có lệnh `wait` |
| `AccessDenied` khi `GetObject` | Policy chưa cập nhật, hoặc sai đường dẫn model | Làm lại Bước 1 và Bước 3 |
| `ValidationException` / `index not found` khi Query | Thiếu GSI `byUserTime` | Làm lại Bước 2 |
| `[stream]` / `[schedule]` luôn báo `Fetched 0` dù có xem video | `LOG_TIMEZONE` sai | So `accessedTime` trong log với giờ hiện tại theo UTC |
| `update-table` báo đang cập nhật | Bảng đang tạo GSI | Chờ GSI `ACTIVE` rồi mới bật stream |
| `create-event-source-mapping` báo `mapping already exists` | Mapping đã được tạo trước đó | Bỏ qua lỗi. Chỉ cần kiểm tra mapping đó đang `Enabled` |
| Không nhận email | Email chưa xác nhận, hoặc thư vào mục Spam | Kiểm tra `PendingConfirmation` ở Bước 6, xem mục Spam |
| IDM báo "cannot download this protected stream" | Lớp bảo vệ của web đang hoạt động | Đây là kết quả tốt. AI là lớp bảo vệ thứ hai, dành cho công cụ vượt qua được lớp này |

---

## Ghi chú về sơ đồ kiến trúc

Khi deploy, có ba điểm thực tế khác với sơ đồ:

1. **Lambda AI dùng container image trên ECR.** Sơ đồ nên có thêm mũi tên ECR → Lambda Anomaly Detection.
2. **Backend được deploy dưới dạng các hàm Lambda** (`securelearn-PlaybackFunction`, `securelearn-CourseFunction`…), không phải ECS/Fargate như khối HUB trên sơ đồ.
3. **Segment video đi qua backend** (`PlaybackController.getSegmentBytes`), không phải presigned URL tải thẳng từ S3 như bước 8 trên sơ đồ. Nhờ vậy mỗi segment đều được ghi log, và AI phát hiện được cả công cụ tải lậu đã vượt qua player.

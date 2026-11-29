# Chức năng khóa tài khoản khi phát hiện bot

Khi một tài khoản bị chấm điểm âm (và là cảnh báo mới, không bị chặn trùng), Lambda sẽ **khóa cứng** tài khoản Cognito đó: vô hiệu hóa (chặn đăng nhập) và buộc đăng xuất mọi phiên.

Mặc định chức năng này **TẮT** (`LOCK_ON_DETECT=false`), để bạn test luồng phát hiện trước. Bật lên khi đã sẵn sàng.

## Nguyên tắc an toàn

- **Tự bỏ qua tài khoản test:** mọi tài khoản bắt đầu bằng `seed-` hoặc `user-` không bị khóa (biến `LOCK_SKIP_PREFIXES`).
- **Danh sách miễn khóa:** thêm email vào `LOCK_SKIP_EMAILS` (ngăn cách bằng dấu phẩy) để không bao giờ khóa, ví dụ tài khoản giáo viên, admin.
- **Khóa theo cửa sổ 5 phút + chống trùng 30 phút:** mỗi tài khoản chỉ bị xử lý một lần trong 30 phút.
- **Lỗi Cognito không làm hỏng phát hiện:** nếu khóa thất bại, Lambda vẫn ghi cảnh báo và gửi email bình thường.
- **Cảnh báo về khóa nhầm:** model báo nhầm khoảng 2% cửa sổ người xem thật. Vì khóa ngay lần đầu nên vẫn có khả năng khóa nhầm. Phải biết cách mở khóa (mục cuối), và nên để sẵn `LOCK_SKIP_EMAILS` cho các tài khoản quan trọng.

## Biến môi trường mới

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `LOCK_ON_DETECT` | `false` | `true` để bật khóa tự động |
| `COGNITO_USER_POOL_ID` | `ap-southeast-1_ocn23tg3K` | User pool chứa tài khoản |
| `LOCK_SKIP_PREFIXES` | `seed-,user-` | Tiền tố tài khoản bỏ qua |
| `LOCK_SKIP_EMAILS` | (trống) | Email không bao giờ khóa |

## Triển khai

Docker Desktop đang bật. Vì `handler.py` đã đổi nên phải build image mới.

> **Mở PowerShell ngay trong thư mục `anomaly-lambda`** (không phụ thuộc máy ai, ổ đĩa nào):
> mở thư mục `anomaly-lambda` bằng File Explorer, bấm vào thanh địa chỉ, gõ `powershell` rồi Enter.
> Dấu nhắc sẽ là `PS ...\anomaly-lambda>`. Mọi lệnh dưới dùng đường dẫn tương đối nên phải đứng ở đây.

```powershell
Get-ChildItem handler.py, lambda-env.json   # kiểm tra đang đứng đúng thư mục
$env:AWS_PROFILE = "vhoang"
$REGION  = "ap-southeast-1"
$ACCOUNT = aws sts get-caller-identity --query Account --output text   # 572805506601
$REPO    = "securelearn-anomaly"
$IMAGE   = "$ACCOUNT.dkr.ecr.$REGION.amazonaws.com/${REPO}:v4"
$FUNC    = "securelearn-anomaly-detection"
$ROLE    = "securelearn-anomaly-lambda-role"

# 1. Sửa file cấu hình cho đúng tài khoản + model v2 + múi giờ UTC (giữ các giá trị đã chạy)
foreach ($f in "lambda-policy.json", "lambda-env.json") {
  (Get-Content $f -Raw) -replace "603283648821|ACCOUNT_ID", $ACCOUNT | Set-Content $f -NoNewline
}
(Get-Content lambda-env.json -Raw) `
  -replace 'isolation_forest_securelearn_v1\.pkl','isolation_forest_securelearn_v2.pkl' `
  -replace '"LOG_TIMEZONE": "[^"]*"','"LOG_TIMEZONE": "UTC"' | Set-Content lambda-env.json -NoNewline

# 2. Cập nhật quyền (thêm quyền khóa Cognito)
aws iam put-role-policy --role-name $ROLE --policy-name securelearn-anomaly-access `
  --policy-document file://lambda-policy.json

# 3. Build image mới và cập nhật code
aws ecr get-login-password --region $REGION | docker login --username AWS --password-stdin "$ACCOUNT.dkr.ecr.$REGION.amazonaws.com"
docker buildx build --platform linux/amd64 --provenance=false --sbom=false -t $IMAGE --push .
aws lambda update-function-code --function-name $FUNC --image-uri $IMAGE --region $REGION --query "LastUpdateStatus"
aws lambda wait function-updated-v2 --function-name $FUNC --region $REGION

# 4. Cập nhật biến môi trường (lúc này LOCK_ON_DETECT vẫn = false)
aws lambda update-function-configuration --function-name $FUNC `
  --environment file://lambda-env.json --region $REGION --query "LastUpdateStatus"
aws lambda wait function-updated-v2 --function-name $FUNC --region $REGION
```

Kiểm tra:

```powershell
aws lambda get-function-configuration --function-name $FUNC --region $REGION `
  --query "Environment.Variables.[MODEL_KEY,LOG_TIMEZONE,LOCK_ON_DETECT,COGNITO_USER_POOL_ID]"
```

Phải ra `models/isolation_forest_securelearn_v2.pkl`, `UTC`, `false`, `ap-southeast-1_ocn23tg3K`.

## Bật và test khóa

> **Test bằng một tài khoản bỏ đi, KHÔNG dùng tài khoản chính.** Tạo một học viên test riêng, ghi danh vào khóa học, rồi dùng tài khoản đó để cào.

Bật khóa:

```powershell
aws lambda update-function-configuration --function-name $FUNC `
  --environment "Variables={LOCK_ON_DETECT=true}" --region $REGION 2>$null
```

> **Lưu ý:** lệnh `--environment Variables={...}` sẽ **ghi đè toàn bộ** biến môi trường. Đừng dùng cách rút gọn này. Thay vào đó sửa `LOCK_ON_DETECT` thành `true` trong file `lambda-env.json` rồi chạy lại lệnh ở Bước 4. Như vậy mới giữ nguyên các biến khác.

Cách đúng để bật:

```powershell
(Get-Content lambda-env.json -Raw) -replace '"LOCK_ON_DETECT": "false"','"LOCK_ON_DETECT": "true"' | Set-Content lambda-env.json -NoNewline
aws lambda update-function-configuration --function-name $FUNC --environment file://lambda-env.json --region $REGION --query "LastUpdateStatus"
aws lambda wait function-updated-v2 --function-name $FUNC --region $REGION
```

Rồi cào bằng tài khoản test:

```powershell
python crawler_sim.py --curl req_test.txt --mode batch
```

Kiểm tra kết quả:

```powershell
# Log: phải thấy dòng [lock] Đã khóa tài khoản ...
aws logs tail /aws/lambda/$FUNC --since 3m --region $REGION --filter-pattern "lock"

# Trạng thái tài khoản trên Cognito: Enabled phải là False
aws cognito-idp admin-get-user --user-pool-id ap-southeast-1_ocn23tg3K `
  --username "<username hoặc email tài khoản test>" --region $REGION --query "Enabled"
```

Tài khoản bị khóa, lần đăng nhập sau sẽ báo lỗi "User is disabled".

## Mở khóa tài khoản

Khi khóa nhầm, hoặc sau khi test xong:

```powershell
aws cognito-idp admin-enable-user --user-pool-id ap-southeast-1_ocn23tg3K `
  --username "<username hoặc email>" --region $REGION
```

Nếu chỉ biết email, tìm username trước:

```powershell
aws cognito-idp list-users --user-pool-id ap-southeast-1_ocn23tg3K `
  --filter 'email = "student@gmail.com"' --region $REGION --query "Users[].Username" --output text
```

Sau khi mở khóa, cập nhật trạng thái bản ghi trong `AnomalyAlert` nếu muốn (không bắt buộc).

## Tắt chức năng khóa

Đổi `LOCK_ON_DETECT` về `false` trong `lambda-env.json` rồi cập nhật lại cấu hình (như mục "Cách đúng để bật" nhưng thay `true` bằng `false`). Khi tắt, hệ thống vẫn phát hiện và cảnh báo, chỉ không tự khóa.

## Điều Lambda làm khi khóa

1. Tìm username trong Cognito theo `email` (nếu userId có `@`) hoặc theo `sub` (nếu là UUID).
2. `admin_user_global_sign_out`: hủy refresh token, các phiên hiện tại không gia hạn được.
3. `admin_disable_user`: chặn mọi lần đăng nhập mới.
4. Ghi `status = LOCKED` và `lockedUser` vào bản ghi `AnomalyAlert`.
5. Email cảnh báo ghi rõ `[ĐÃ KHÓA]` bên cạnh tài khoản.

> Access token hiện tại của kẻ tấn công vẫn còn hiệu lực tới khi hết hạn (thường khoảng 1 giờ). Sau đó không gia hạn được vì đã bị global sign-out. Nếu cần chặn tức thì cả token đang dùng, cần thêm khóa mềm ở backend (kiểm tra trạng thái trước khi cấp/chấp nhận token phát) — chưa làm trong bản này.

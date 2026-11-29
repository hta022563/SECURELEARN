"""
SecureLearn - Lambda Anomaly Detection

Đọc log do backend Spring Boot ghi vào bảng AccessLog (model FCAJ.SecureLearn.Model.AccessLog):
  PK userEmail, SK logId
  GSI LogInADay : actionType + accessedTime   (backend đã dùng sẵn)
  GSI byUserTime: userEmail  + accessedTime   (thêm cho Lambda)

Hai cách kích hoạt (khớp sơ đồ kiến trúc):
  1. DynamoDB Stream của bảng AccessLog (luồng chính, gần thời gian thực):
     event có "Records" -> chỉ chấm điểm các user vừa có log INSERT mới (query GSI byUserTime).
  2. EventBridge mỗi 5 phút (dự phòng): event không có "Records"
     -> quét log 5 phút gần nhất của các action video qua GSI LogInADay.

Mỗi lần chạy: chuyển log backend về dạng MANIFEST / CHUNK / ERROR, tính 12 feature cho từng user,
chấm điểm bằng Isolation Forest (tải từ S3), ghi AnomalyAlert và gửi email qua SNS.
"""
import io
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import boto3
import joblib
import numpy as np
import pandas as pd
from boto3.dynamodb.conditions import Key

_model = None
_features = None

# Các actionType liên quan tới phát video (backend: LogInterceptor / LogService)
VIDEO_ACTIONS = ["PLAYBACK", "MANIFEST_REQUEST", "KEY_REQUEST", "SEGMENT_REQUEST"]
# Đổi về tên action mà model đã học. PLAYBACK / KEY_REQUEST thành công không dùng làm feature.
ACTION_MAP = {"SEGMENT_REQUEST": "CHUNK", "MANIFEST_REQUEST": "MANIFEST"}


def env(name, default=None):
    value = os.environ.get(name, default)
    if value is None:
        raise RuntimeError(f"Thiếu biến môi trường {name}")
    return value


def iso(dt):
    """Thời điểm UTC dạng 2026-11-10T08:30:00.000Z (dùng cho bảng AnomalyAlert)."""
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def log_tz():
    """Múi giờ mà backend dùng khi ghi accessedTime (LocalDateTime không kèm múi giờ)."""
    return ZoneInfo(env("LOG_TIMEZONE", "UTC"))


def log_time(dt):
    """Định dạng giống backend ghi LocalDateTime: 2026-11-23T14:20:01.123456 (giờ địa phương, không có Z)."""
    return dt.astimezone(log_tz()).replace(tzinfo=None).isoformat(timespec="microseconds")


def time_bounds(now, lookback_min):
    # +1 giây ở đầu trên để không lỡ bản ghi vừa ghi xong
    return log_time(now - timedelta(minutes=lookback_min)), log_time(now + timedelta(seconds=1))


def query_all(table, **kwargs):
    items = []
    while True:
        resp = table.query(**kwargs)
        items.extend(resp["Items"])
        if "LastEvaluatedKey" not in resp:
            return items
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


# ---------------------------------------------------------------- model
def load_model():
    """Tải model từ S3 một lần, giữ lại cho các lần gọi sau (warm start)."""
    global _model, _features
    if _model is None:
        key = env("MODEL_KEY", "models/isolation_forest_securelearn_v1.pkl")
        body = boto3.client("s3").get_object(Bucket=env("MODEL_BUCKET"), Key=key)["Body"].read()
        _model = joblib.load(io.BytesIO(body))
        _features = list(_model.feature_names_in_)
        print(f"Loaded model {key} with {len(_features)} features")
    return _model, _features


# ---------------------------------------------------------------- logs
def fetch_logs(now, lookback_min):
    """Luồng dự phòng: query GSI LogInADay (actionType + accessedTime) cho từng action video."""
    table = boto3.resource("dynamodb").Table(env("ACCESS_LOG_TABLE", "AccessLog"))
    lo, hi = time_bounds(now, lookback_min)
    items = []
    for action in VIDEO_ACTIONS:
        items += query_all(
            table,
            IndexName=env("ACCESS_LOG_TIME_INDEX", "LogInADay"),
            KeyConditionExpression=Key("actionType").eq(action) & Key("accessedTime").between(lo, hi),
        )
    return items


def fetch_user_logs(users, now, lookback_min):
    """Luồng stream: query GSI byUserTime (userEmail + accessedTime) cho từng user trong lô."""
    table = boto3.resource("dynamodb").Table(env("ACCESS_LOG_TABLE", "AccessLog"))
    lo, hi = time_bounds(now, lookback_min)
    items = []
    for user in users:
        items += query_all(
            table,
            IndexName=env("ACCESS_LOG_USER_INDEX", "byUserTime"),
            KeyConditionExpression=Key("userEmail").eq(user) & Key("accessedTime").between(lo, hi),
        )
    return items


def users_from_stream(event):
    """Lấy danh sách userEmail (không trùng) từ các bản ghi INSERT của action video trong event Stream."""
    users = set()
    for record in event.get("Records", []):
        if record.get("eventName") != "INSERT":
            continue
        image = record.get("dynamodb", {}).get("NewImage", {})
        if image.get("actionType", {}).get("S") not in VIDEO_ACTIONS:
            continue
        user = image.get("userEmail", {}).get("S")
        if user:
            users.add(user)
    return sorted(users)


def to_frame(items):
    """
    Chuyển log backend về dạng model đã học:
      userEmail -> userId, actionType -> action (CHUNK / MANIFEST / ERROR),
      segmentCount -> chunkIndex, totalSegments -> totalChunks,
      ipAddress -> ip, device_fingerprint -> deviceId, accessedTime (giờ địa phương) -> ts_ms (UTC).
    """
    df = pd.DataFrame(items)
    for col in ["userEmail", "actionType", "accessedTime", "statusCode", "segmentCount",
                "totalSegments", "ipAddress", "device_fingerprint"]:
        if col not in df.columns:
            df[col] = None
    df = df[df["actionType"].isin(VIDEO_ACTIONS) & df["userEmail"].notna() & df["accessedTime"].notna()].copy()
    if df.empty:
        return pd.DataFrame(columns=["userId", "action", "ts_ms", "chunkIndex", "totalChunks", "ip", "deviceId"])

    status = pd.to_numeric(df["statusCode"], errors="coerce").fillna(200)
    df["action"] = np.where(status >= 400, "ERROR", df["actionType"].map(ACTION_MAP))
    df = df[df["action"].notna()].copy()  # bỏ PLAYBACK / KEY_REQUEST thành công

    ts = pd.to_datetime(df["accessedTime"], format="ISO8601").dt.tz_localize(log_tz()).dt.tz_convert("UTC")
    df["ts_ms"] = (ts - pd.Timestamp("1970-01-01", tz="UTC")) / pd.Timedelta(milliseconds=1)

    is_chunk = df["action"] == "CHUNK"
    df["chunkIndex"] = pd.to_numeric(df["segmentCount"], errors="coerce").where(is_chunk)
    # Backend chưa ghi tổng số segment của bài học -> dùng giá trị mặc định (xem README)
    default_total = float(env("DEFAULT_TOTAL_CHUNKS", "600"))
    df["totalChunks"] = pd.to_numeric(df["totalSegments"], errors="coerce").fillna(default_total).where(is_chunk)

    df["userId"] = df["userEmail"]
    df["ip"] = df["ipAddress"]
    # Backend ghi "unknown" khi thiếu header X-Device-Fingerprint -> không tính là một thiết bị
    df["deviceId"] = df["device_fingerprint"].where(df["device_fingerprint"] != "unknown")
    return df


# ---------------------------------------------------------------- features
def compute_features(g, window):
    """
    Tính 12 feature trên `window` request gần nhất của 1 user.
    QUAN TRỌNG: định nghĩa ở đây phải KHỚP với notebook train.
    Nếu notebook tính khác (ví dụ sequential_ratio), sửa hàm này cho giống.
    """
    g = g.sort_values("ts_ms").tail(window)
    chunks = g[g["action"] == "CHUNK"]
    t = chunks["ts_ms"].to_numpy(dtype=float)
    iv = np.diff(t) if len(t) > 1 else np.array([0.0])
    idx = chunks["chunkIndex"].dropna().astype(int).to_numpy()
    total_chunks = chunks["totalChunks"].dropna()
    n_total = len(g)
    n_chunks = max(len(chunks), 1)

    return {
        "avg_download_interval": float(iv.mean()),
        "median_download_interval": float(np.median(iv)),
        "std_download_interval": float(iv.std()),
        "min_download_interval": float(iv.min()),
        "total_requests": float(n_total),
        "unique_chunk_count": float(len(set(idx))),
        "sequential_ratio": float(np.mean(np.diff(idx) == 1)) if len(idx) > 1 else 0.0,
        "coverage_ratio": float(len(set(idx)) / total_chunks.max())
        if len(total_chunks) and total_chunks.max() > 0 else 1.0,
        "error_rate": float((g["action"] == "ERROR").sum() / n_total),
        "manifest_to_chunk_ratio": float((g["action"] == "MANIFEST").sum() / n_chunks),
        "unique_ip_count": float(g["ip"].dropna().nunique()),
        "unique_device_count": float(g["deviceId"].dropna().nunique()),
    }


def score_users(df, model, features, window, min_requests):
    rows, users = [], []
    for user_id, g in df.groupby("userId"):
        if len(g) < min_requests:  # quá ít dữ liệu -> bỏ qua, tránh báo nhầm
            continue
        rows.append(compute_features(g, window))
        users.append(user_id)
    if not rows:
        return pd.DataFrame()
    X = pd.DataFrame(rows, index=users)[features]
    X["score"] = model.decision_function(X[features])
    return X


# ---------------------------------------------------------------- alerts
def recently_alerted(table, user_id, now, minutes):
    resp = table.query(
        KeyConditionExpression=Key("userId").eq(user_id)
        & Key("alertTime").gte(iso(now - timedelta(minutes=minutes))),
        Limit=1,
    )
    return resp["Count"] > 0


# ---------------------------------------------------------------- khóa tài khoản
def _skip_lock(user_id):
    """Không khóa tài khoản test hoặc tài khoản trong danh sách bỏ qua."""
    prefixes = tuple(p for p in env("LOCK_SKIP_PREFIXES", "seed-,user-").split(",") if p)
    if user_id.startswith(prefixes):
        return True
    allow = {u.strip().lower() for u in env("LOCK_SKIP_EMAILS", "").split(",") if u.strip()}
    return user_id.lower() in allow


def record_revocation(sub):
    """Ghi {sub, revokedAt, ttl} vào bảng RevokedUsers ngay lập tức.

    Lambda securelearn-revoke-writer (EventBridge + CloudTrail) cũng ghi dòng này, nhưng
    CloudTrail có thể trễ vài phút; ghi trực tiếp để backend chặn token cũ ngay.
    revokedAt chỉ được tăng, không bao giờ lùi.
    """
    table_name = os.environ.get("REVOKED_TABLE")
    if not table_name:
        return
    now = int(datetime.now(timezone.utc).timestamp())
    ttl = now + int(env("REVOKE_TTL_SECONDS", "3600"))
    try:
        boto3.resource("dynamodb").Table(table_name).put_item(
            Item={"sub": sub, "revokedAt": now, "ttl": ttl, "source": "anomaly-lambda"},
            ConditionExpression="attribute_not_exists(#s) OR revokedAt < :t",
            ExpressionAttributeNames={"#s": "sub"},
            ExpressionAttributeValues={":t": now},
        )
        print(f"[lock] Đã ghi RevokedUsers sub={sub} revokedAt={now}")
    except Exception as e:  # ConditionalCheckFailed = đã có revokedAt mới hơn; lỗi khác không làm hỏng luồng
        print(f"[lock] Không ghi RevokedUsers cho {sub}: {e}")


def lock_account(user_id):
    """Vô hiệu hóa tài khoản Cognito ứng với userEmail (hoặc sub) và buộc đăng xuất mọi phiên.

    AccessLog có khi lưu email, có khi lưu sub (UUID). Tìm username theo đúng loại rồi khóa.
    Trả về username đã khóa, hoặc None nếu không tìm thấy / không khóa.
    """
    pool = env("COGNITO_USER_POOL_ID")
    cognito = boto3.client("cognito-idp")
    attr = "email" if "@" in user_id else "sub"
    try:
        resp = cognito.list_users(UserPoolId=pool, Filter=f'{attr} = "{user_id}"', Limit=1)
        users = resp.get("Users", [])
        if not users:
            print(f"[lock] Không tìm thấy tài khoản Cognito cho {user_id}, bỏ qua")
            return None
        username = users[0]["Username"]
        sub = next((a["Value"] for a in users[0].get("Attributes", []) if a["Name"] == "sub"), username)
        cognito.admin_user_global_sign_out(UserPoolId=pool, Username=username)  # hủy refresh token
        cognito.admin_disable_user(UserPoolId=pool, Username=username)          # chặn đăng nhập
        print(f"[lock] Đã khóa tài khoản {user_id} (username={username})")
        record_revocation(sub)
        return username
    except Exception as e:  # lỗi Cognito không được làm hỏng luồng phát hiện
        print(f"[lock] Lỗi khi khóa {user_id}: {e}")
        return None


def save_and_notify(anomalies, now, features):
    table = boto3.resource("dynamodb").Table(env("ALERT_TABLE", "AnomalyAlert"))
    dedup_min = int(env("DEDUP_MINUTES", "30"))
    lock_on = env("LOCK_ON_DETECT", "false").lower() == "true"
    new_alerts = []
    for user_id, row in anomalies.iterrows():
        if recently_alerted(table, user_id, now, dedup_min):
            continue
        # Khóa cứng ngay lần đầu phát hiện (nếu bật), trừ tài khoản test
        locked = None
        if lock_on and not _skip_lock(user_id):
            locked = lock_account(user_id)
        feats = {f: round(float(row[f]), 4) for f in features}
        table.put_item(Item={
            "userId": user_id,
            "alertTime": iso(now),
            "alertId": str(uuid.uuid4()),
            "score": Decimal(str(round(float(row["score"]), 4))),
            "status": "LOCKED" if locked else "OPEN",
            "lockedUser": locked,
            "modelKey": env("MODEL_KEY", "models/isolation_forest_securelearn_v1.pkl"),
            "features": json.loads(json.dumps(feats), parse_float=Decimal),
        })
        new_alerts.append((user_id, float(row["score"]), feats, locked))

    if new_alerts:
        lines = [f"Phát hiện {len(new_alerts)} tài khoản có hành vi bất thường lúc {iso(now)}:\n"]
        for user_id, score, f, locked in new_alerts:
            trang_thai = "ĐÃ KHÓA" if locked else "chưa khóa"
            lines.append(
                f"- User {user_id} [{trang_thai}] | score={score:.3f} | requests={f['total_requests']:.0f} "
                f"| avg_interval={f['avg_download_interval']:.0f}ms "
                f"| IPs={f['unique_ip_count']:.0f} | devices={f['unique_device_count']:.0f}"
            )
        boto3.client("sns").publish(
            TopicArn=env("SNS_TOPIC_ARN"),
            Subject=f"[SecureLearn] {len(new_alerts)} canh bao bat thuong",
            Message="\n".join(lines),
        )
    return new_alerts


# ---------------------------------------------------------------- entry
def lambda_handler(event, context):
    now = datetime.now(timezone.utc)
    lookback = int(env("LOOKBACK_MINUTES", "5"))
    window = int(env("WINDOW_SIZE", "50"))
    min_requests = int(env("MIN_REQUESTS", "10"))
    threshold = float(env("SCORE_THRESHOLD", "0"))  # 0 = ngưỡng mặc định của model

    if "Records" in (event or {}):
        mode = "stream"
        user_ids = users_from_stream(event)
        if not user_ids:
            return {"mode": mode, "logs": 0, "users_scored": 0, "anomalies": 0}
        model, features = load_model()
        items = fetch_user_logs(user_ids, now, lookback)
        print(f"[stream] {len(user_ids)} users, fetched {len(items)} log items")
    else:
        mode = "schedule"
        model, features = load_model()
        items = fetch_logs(now, lookback)
        print(f"[schedule] Fetched {len(items)} log items from last {lookback} minutes")

    if not items:
        return {"mode": mode, "logs": 0, "users_scored": 0, "anomalies": 0}

    scored = score_users(to_frame(items), model, features, window, min_requests)
    if scored.empty:
        return {"mode": mode, "logs": len(items), "users_scored": 0, "anomalies": 0}

    print(scored[["score"]].to_string())
    anomalies = scored[scored["score"] < threshold]
    # DEDUP_MINUTES chống gửi trùng khi stream và schedule cùng thấy một user
    new_alerts = save_and_notify(anomalies, now, features) if not anomalies.empty else []
    return {
        "mode": mode,
        "logs": len(items),
        "users_scored": len(scored),
        "anomalies": len(anomalies),
        "new_alerts": len(new_alerts),
    }

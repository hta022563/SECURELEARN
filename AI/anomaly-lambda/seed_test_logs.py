"""
Bơm log giả lập vào bảng AccessLog, đúng định dạng backend Spring Boot ghi
(FCAJ.SecureLearn.Model.AccessLog), để test Lambda mà không cần web.
Tạo 3 user: xem bình thường, crawler tải dồn dập, và chia sẻ tài khoản.
Chạy: python seed_test_logs.py   (cần AWS CLI đã `aws configure`)
"""
import random
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TABLE = "AccessLog"
REGION = "ap-southeast-1"
# Phải giống biến LOG_TIMEZONE của Lambda (backend ghi LocalDateTime theo giờ của máy chạy backend)
LOG_TIMEZONE = "UTC"
LESSON_ID = "00000000-0000-0000-0000-000000005eed"


def local_time(dt):
    """Giống LocalDateTime.now() của backend: giờ địa phương, không có múi giờ."""
    return dt.astimezone(ZoneInfo(LOG_TIMEZONE)).replace(tzinfo=None).isoformat(timespec="microseconds")


def make_user(email, start, intervals_ms, ips, devices):
    events, t = [], start
    first = random.randint(0, 200)
    events.append(("PLAYBACK", t, None))
    events.append(("MANIFEST_REQUEST", t, None))
    events.append(("KEY_REQUEST", t, None))
    for i, gap in enumerate(intervals_ms):
        t = t + timedelta(milliseconds=gap)
        events.append(("SEGMENT_REQUEST", t, first + i))
    out = []
    for k, (action, ts, seg) in enumerate(events):
        out.append({
            "userEmail": email,
            "logId": "VID" + str(uuid.uuid4()),
            "accessedTime": local_time(ts),
            "actionType": action,
            "ipAddress": ips[k % len(ips)],
            "userAgent": "seed-test",
            "device_fingerprint": devices[k % len(devices)],
            "statusCode": 200,
            "segmentCount": seg if seg is not None else 0,
            "downloadInterval": 0,
            "lessonId": LESSON_ID,
        })
    return out


def generate_items(now=None):
    now = now or datetime.now(timezone.utc)
    start = now - timedelta(minutes=4)
    random.seed(7)
    # Phân phối gần với dữ liệu train: ~3.9s/chunk, 1 lần buffer nhanh lúc đầu
    normal_gaps = [300, 60] + [max(1500, random.gauss(3980, 760)) for _ in range(47)]
    crawler_gaps = [max(8, random.gauss(50, 20)) for _ in range(49)]
    return (
        make_user("seed-normal-001@securelearn.test", start, normal_gaps, ["14.161.20.5"], ["dev-a"])
        + make_user("seed-crawler-002@securelearn.test", start, crawler_gaps, ["113.22.8.9"], ["dev-b"])
        + make_user("seed-sharing-003@securelearn.test", start, normal_gaps,
                    [f"171.24.0.{i}" for i in range(8)], [f"dev-s{i}" for i in range(6)])
    )


if __name__ == "__main__":
    import boto3
    table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE)
    items = generate_items()
    with table.batch_writer() as batch:
        for item in items:
            batch.put_item(Item=item)
    print(f"Đã ghi {len(items)} log giả lập vào {TABLE}")

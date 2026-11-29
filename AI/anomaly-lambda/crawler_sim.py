"""
SecureLearn - Bộ tạo lưu lượng CRAWLER để KIỂM THỬ phát hiện bất thường
========================================================================

MỤC ĐÍCH: tạo đúng dấu vết của một công cụ tải lậu (nhiều request segment dồn dập)
để kiểm tra xem Lambda Anomaly Detection có phát hiện và cảnh báo hay không.

CÔNG CỤ NÀY LÀM:
  * Đăng nhập bằng JWT của một tài khoản học viên thật (lấy từ trình duyệt).
  * Gọi /playback để lấy token phát, rồi gọi /manifest để biết số segment.
  * Gọi dồn dập /segment/{i} với nhịp độ / thứ tự cấu hình được (giả lập các kiểu bot).

CÔNG CỤ NÀY KHÔNG LÀM (cố ý, để không phải là công cụ tải lậu dùng được):
  * KHÔNG lưu nội dung segment ra đĩa — tải về rồi bỏ.
  * KHÔNG lấy khóa AES để giải mã.
  * KHÔNG ghép segment thành file video xem được.

Chỉ dùng trên hệ thống của chính bạn (web local), để kiểm thử.

Cách lấy JWT:
  1. Mở web, đăng nhập, mở một bài học và bấm Play.
  2. F12 > tab Network > lọc "manifest" hoặc "segment".
  3. Bấm vào một request > tab Headers > mục Request Headers > copy phần sau "authorization: Bearer ".
  4. Trên URL request đó cũng có lessonId (phần UUID sau /lesson/).

Chạy:
  python crawler_sim.py --jwt "<JWT>" --lesson "<lessonId>" --mode batch
"""
import argparse
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse


def parse_curl(path):
    """Đọc file 'Copy as cURL' (cmd hoặc bash) từ DevTools -> lấy base, lesson, jwt.

    Nhờ vậy không phải tìm JWT / lessonId thủ công trong DevTools.
    """
    text = open(path, encoding="utf-8-sig", errors="ignore").read()
    # URL: token đầu tiên dạng http(s)://... (bỏ ^ của cmd và \ của bash, bỏ dấu nháy)
    cleaned = text.replace("^", "").replace("\\\n", " ").replace("`", "")
    url_m = re.search(r'["\']?(https?://[^\s"\']+)', cleaned)
    if not url_m:
        sys.exit(f"Không tìm thấy URL trong {path}. Hãy chắc đã Copy as cURL.")
    url = url_m.group(1)
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    lesson_m = re.search(r"/lesson/([0-9a-fA-F-]{36})", url)
    if not lesson_m:
        sys.exit(f"Không tìm thấy lessonId trong URL: {url}")
    lesson = lesson_m.group(1)
    jwt_m = re.search(r"[Aa]uthorization:\s*Bearer\s+([A-Za-z0-9._-]+)", cleaned)
    if not jwt_m:
        sys.exit("Không tìm thấy 'authorization: Bearer ...' trong file. "
                 "Copy as cURL phải lấy từ một request có đăng nhập.")
    return base, lesson, jwt_m.group(1)

try:
    import requests
except ImportError:
    sys.exit("Thiếu thư viện requests. Chạy: pip install requests")


def get_token_and_manifest(sess, base, lesson, jwt):
    """Gọi /playback -> lấy token, rồi /manifest -> đếm số segment."""
    h = {"Authorization": f"Bearer {jwt}"}
    r = sess.get(f"{base}/api/v1/lesson/{lesson}/playback", headers=h, timeout=15)
    if r.status_code == 401:
        sys.exit("401: JWT sai hoặc đã hết hạn. Lấy lại từ trình duyệt.")
    if r.status_code == 403:
        sys.exit("403: tài khoản không có quyền xem bài học này (chưa ghi danh?).")
    r.raise_for_status()
    playback_url = r.json().get("playbackUrl", "")
    m = re.search(r"[?&]token=([^&]+)", playback_url)
    if not m:
        sys.exit(f"Không tìm thấy token trong playbackUrl: {playback_url}")
    token = m.group(1)

    r = sess.get(f"{base}/api/v1/lesson/{lesson}/manifest", params={"token": token}, headers=h, timeout=15)
    r.raise_for_status()
    seg_ids = sorted({int(x) for x in re.findall(r"segment/(\d+)", r.text)})
    return token, seg_ids


def request_segment(sess, base, lesson, seg_id, token, jwt):
    """Gọi 1 segment, ĐỌC rồi BỎ nội dung (không lưu, không giải mã)."""
    t0 = time.perf_counter()
    try:
        r = sess.get(f"{base}/api/v1/lesson/{lesson}/segment/{seg_id}",
                     params={"token": token}, headers={"Authorization": f"Bearer {jwt}"},
                     timeout=15)
        n = len(r.content)   # đọc để backend ghi log SEGMENT_REQUEST, rồi bỏ
        status = r.status_code
        del r
        return seg_id, status, n, (time.perf_counter() - t0) * 1000
    except requests.RequestException as e:
        return seg_id, "ERR", 0, (time.perf_counter() - t0) * 1000


def run(args):
    base = args.base.rstrip("/")
    sess = requests.Session()
    print(f"-> Lấy token & manifest cho bài học {args.lesson} ...")
    token, seg_ids = get_token_and_manifest(sess, base, args.lesson, args.jwt)
    if not seg_ids:
        seg_ids = list(range(args.segments))
        print(f"   Manifest không liệt kê segment, dùng 0..{args.segments - 1}")
    print(f"   Có {len(seg_ids)} segment. Chế độ: {args.mode}, {args.threads} luồng.\n")

    order = list(seg_ids)
    if args.mode == "jump":          # tải không theo thứ tự (bot đa luồng)
        import random
        random.shuffle(order)
    # batch & slow: tải tuần tự; slow có nghỉ giữa các segment

    t_start = time.time()
    done = ok = total_bytes = 0
    with ThreadPoolExecutor(max_workers=args.threads) as ex:
        futures = []
        for seg_id in order:
            futures.append(ex.submit(request_segment, sess, base, args.lesson, seg_id, token, args.jwt))
            if args.delay_ms:       # slow mode: giãn nhịp phát request
                time.sleep(args.delay_ms / 1000)
        for f in as_completed(futures):
            seg_id, status, n, ms = f.result()
            done += 1
            if status == 200:
                ok += 1
                total_bytes += n
            elif status != "ERR" and done <= 10:
                print(f"   [{done}] segment {seg_id}: HTTP {status}")
            if done <= 5 or done % 25 == 0:
                print(f"   [{done}/{len(order)}] segment {seg_id}: {status}, {n} bytes, {ms:.0f} ms")

    dt = time.time() - t_start
    print(f"\n=== Xong trong {dt:.1f}s: {ok}/{len(order)} segment OK, "
          f"{total_bytes/1e6:.1f} MB đã tải (và bỏ), {len(order)/dt:.1f} segment/giây ===")
    print("Giờ kiểm tra: aws logs tail /aws/lambda/securelearn-anomaly-detection --since 3m --region ap-southeast-1")
    print("Tài khoản này sẽ bị chấm điểm âm và có email cảnh báo nếu phát hiện đúng.")


def main():
    ap = argparse.ArgumentParser(description="Bộ tạo lưu lượng crawler để test phát hiện (KHÔNG giải mã/lưu video).")
    ap.add_argument("--curl", help="file 'Copy as cURL' từ DevTools (tự lấy base, lesson, jwt)")
    ap.add_argument("--jwt", help="JWT Bearer (nếu không dùng --curl)")
    ap.add_argument("--lesson", help="lessonId (UUID) của bài học (nếu không dùng --curl)")
    ap.add_argument("--base", default="http://localhost:8080", help="URL gốc của backend (mặc định localhost:8080)")
    ap.add_argument("--mode", choices=["batch", "jump", "slow"], default="batch",
                    help="batch: tải tuần tự tốc độ cao | jump: đa luồng xáo thứ tự | slow: crawler chậm có giãn nhịp")
    ap.add_argument("--threads", type=int, default=8, help="số luồng tải song song")
    ap.add_argument("--delay-ms", type=float, default=0, help="nghỉ giữa các request (dùng cho mode slow, vd 300)")
    ap.add_argument("--segments", type=int, default=50, help="số segment nếu manifest không liệt kê được")
    args = ap.parse_args()
    # Mặc định dùng req.txt nằm cùng thư mục với script (chạy từ thư mục nào cũng được)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    default_curl = os.path.join(script_dir, "req.txt")
    if not args.curl and not (args.jwt and args.lesson) and os.path.isfile(default_curl):
        args.curl = default_curl
    if args.curl and not os.path.isfile(args.curl):
        alt = os.path.join(script_dir, args.curl)
        if os.path.isfile(alt):
            args.curl = alt
        else:
            sys.exit(f"Không tìm thấy file cURL: {args.curl}")
    if args.curl:
        args.base, args.lesson, args.jwt = parse_curl(args.curl)
        print(f"-> Từ {args.curl}: base={args.base}, lesson={args.lesson}, jwt=...{args.jwt[-12:]}")
    if not args.jwt or not args.lesson:
        sys.exit("Thiếu thông tin. Dùng --curl req.txt, HOẶC cả --jwt và --lesson.")
    if args.mode == "slow" and not args.delay_ms:
        args.delay_ms = 300
    run(args)


if __name__ == "__main__":
    main()

# iOS Shortcut Video Downloader (Facebook & TikTok) — AWS Lambda 0 USD/tháng

Backend tải video **Facebook & TikTok** (không watermark, có đầy đủ âm thanh HD, ưu tiên codec **H.264 + AAC** tương thích tuyệt đối với **Ảnh/Photos trên iPhone**) được thiết kế riêng để chạy trên **AWS Lambda với chi phí 0 USD/tháng lâu dài** (AWS Always Free — không hết hạn sau 12 tháng).

---

## 1. Tại sao kiến trúc này có chi phí 0 USD/tháng?

Hầu hết hướng dẫn deploy `yt-dlp` lên AWS Lambda dùng **Docker/ECR + S3 + API Gateway**, dẫn tới phát sinh phí nhỏ sau 12 tháng Free Tier. Project này **loại bỏ hoàn toàn S3, ECR và API Gateway**:

| Thành phần AWS | Cấu hình trong project | Hạn mức Always Free (vĩnh viễn) | Chi phí cá nhân |
|---|---|---|---|
| **AWS Lambda** | `arm64` (Graviton2), Python 3.12, 1024 MB RAM | 1.000.000 request + 400.000 GB-giây / tháng (~40.000 video/tháng) | **0 USD** |
| **Lưu trữ tạm `/tmp`** | Giữ đúng mặc định **512 MB** | 512 MB luôn miễn phí | **0 USD** |
| **Lưu trữ code & Layer** | Upload thẳng ZIP (< 50 MB) không qua S3/ECR | 75 GB code storage miễn phí | **0 USD** |
| **Lambda Function URL** | `InvokeMode: RESPONSE_STREAM` (stream trực tiếp tới **200 MB**) | Miễn phí Function URL; 6 MB đầu/request + 100 GiB/tháng response streaming miễn phí | **0 USD** |
| **CloudWatch Logs** | Tự đặt **giữ log 7 ngày** + tắt access log | 5 GB ingestion + 5 GB lưu trữ / tháng | **0 USD** |
| **IAM Role** | Quyền cơ bản `AWSLambdaBasicExecutionRole` | Luôn miễn phí | **0 USD** |

> **Mẹo an tâm tuyệt đối**: Vào **AWS Billing → Budgets → Create budget → Use a template → Zero spend budget** (miễn phí). AWS sẽ gửi email cảnh báo ngay nếu tài khoản dự kiến phát sinh quá **0,01 USD**.

### Kiến trúc luồng xử lý
```
iPhone (Share Sheet / Clipboard)
   │  POST /download  (Header: X-API-Key, JSON: {"url": "..."})
   ▼
AWS Lambda Function URL (RESPONSE_STREAM, tối đa 200 MB)
   ├── Layer 1: AWS Lambda Web Adapter (official AWS ARM64 layer)
   ├── Layer 2: Static ARM64 ffmpeg (~24 MB ZIP)
   └── Code: Starlette + Uvicorn + yt-dlp[default,curl-cffi] (~21 MB ZIP)
         ├── Tự tách URL từ caption share TikTok/FB + kiểm tra whitelist domain (chống SSRF)
         ├── Dùng curl_cffi giả lập TLS trình duyệt chống chặn 403
         ├── Tải + ghép video/audio HD thành MP4 chuẩn H.264/AAC (+faststart) trong /tmp
         └── Stream trực tiếp MP4 về iPhone (chunk 64 KiB) & xóa sạch /tmp ngay lập tức
```

---

## 2. Yêu cầu trước khi deploy

1. **Tài khoản AWS** đã cài **AWS CLI v2** và đăng nhập:
   ```bash
   # Cài AWS CLI trên macOS (nếu chưa có):
   # https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html
   aws configure
   ```
   *(Nên chọn Default region là `ap-southeast-1` — Singapore — để tốc độ tải từ Việt Nam nhanh nhất.)*
2. Đã có **`uv`** (khuyến nghị, build cực nhanh không cần Docker) hoặc `pip3`, `curl`, `zip`, `tar`, `python3`.

---

## 3. Deploy lên AWS Lambda

Bạn có thể deploy theo **1 trong 2 cách** (cả 2 đều tạo cùng 1 hệ thống 0 USD/tháng):

### Cách A: Deploy trực tiếp từ GitHub Actions (không cần cài AWS CLI trên máy)
1. Vào **GitHub Repo → Settings → Secrets and variables → Actions → Secrets**, thêm:
   - `AWS_ACCESS_KEY_ID` & `AWS_SECRET_ACCESS_KEY` *(từ IAM User trên AWS)*
   - `APP_API_KEY` *(tự đặt 1 chuỗi bí mật dài bất kỳ để bảo vệ API cho iOS Shortcut)*
2. Vào tab **Actions → Deploy AWS Lambda (Full Setup) → Run workflow**.
3. Đợi ~1–2 phút, mở run vừa xong để lấy **Endpoint cho iOS Shortcut** (`https://xxxx.lambda-url.ap-southeast-1.on.aws/download`) và dán phần **Function URL** (không có `/download`) vào Secret `LAMBDA_FUNCTION_URL` để bật tự động cập nhật `yt-dlp`.

### Cách B: Deploy từ máy tính (1 lệnh duy nhất)

```bash
cd ios-video-downloader
./scripts/deploy_lambda.sh
```

Script sẽ tự động thực hiện toàn bộ:
1. Tạo IAM Role và đặt CloudWatch Logs retention **7 ngày**.
2. Tải bản `ffmpeg` static cho `arm64`, đóng gói & publish Lambda Layer (~24 MB).
3. Cross-build gói Python `arm64` (Python 3.12) gồm `yt-dlp`, `curl_cffi`, `starlette`, `uvicorn` (~21 MB).
4. Tạo/cập nhật Lambda Function (`arm64`, 1024 MB RAM, 512 MB `/tmp`), gắn AWS Lambda Web Adapter Layer.
5. Tạo Lambda Function URL ở chế độ `RESPONSE_STREAM`, cấp quyền public URL và chạy health check.
6. Tự sinh `API_KEY` ngẫu nhiên (và giữ nguyên key cũ ở các lần deploy sau) rồi in ra:
   - **Endpoint cho iOS Shortcut**: `https://xxxx.lambda-url.ap-southeast-1.on.aws/download`
   - **Header `X-API-Key`**: `<chuỗi bí mật>`

Bạn có thể tùy biến cấu hình bằng cách tạo file `.env` từ `.env.example`:
```bash
cp .env.example .env
# Sửa API_KEY, AWS_REGION, COOKIES_B64... nếu cần rồi chạy lại ./scripts/deploy_lambda.sh
```

---

## 4. Tạo iOS Shortcut trên iPhone (mất ~2 phút)

Mở ứng dụng **Phím tắt (Shortcuts)** trên iPhone → bấm **`+`** để tạo phím tắt mới → đặt tên **`Tải Video FB / TikTok`**:

### Bước 1: Bật Share Sheet & lấy link dự phòng từ Clipboard
1. Chạm vào mũi tên cạnh tên phím tắt (hoặc nút **`(i)`** ở dưới) → **Chi tiết** (*Details*) → bật **Hiển thị trong Bảng chia sẻ** (*Show in Share Sheet*).
2. Quay lại hành động đầu tiên vừa xuất hiện: **"Nhận `Bất kỳ` đầu vào từ Bảng chia sẻ"** (*Receive Any input from Share Sheet*):
   - Chạm vào `Bất kỳ` (*Any*) → bỏ chọn tất cả, chỉ tích **URL** và **Văn bản** (*URLs*, *Text*).
   - Chạm dòng **"Nếu không có đầu vào nào"** (*If there's no input*) → đổi thành **Lấy Bảng nhớ tạm** (*Get Clipboard*).
   *(Nhờ vậy bạn vừa bấm Share trong app TikTok/FB được, vừa copy link rồi bấm thẳng icon Shortcut ngoài màn hình chính cũng chạy!)*

### Bước 2: Thêm lần lượt các hành động (Actions)

1. **Lấy URL từ đầu vào** (*Get URLs from Input*)
   - Đầu vào: `Đầu vào phím tắt` (*Shortcut Input*)
2. **Lấy mục từ danh sách** (*Get Item from List*)
   - Lấy **Mục đầu tiên** (*First Item*) từ `URL`
3. **Lấy nội dung của URL** (*Get Contents of URL*)
   - **URL**: dán `https://<your-id>.lambda-url.ap-southeast-1.on.aws/download.mp4` *(hoặc `/download` đều được)*
   - Mở rộng mũi tên **`>`**:
     - **Phương thức** (*Method*): **`POST`**
     - **Tiêu đề** (*Headers*) → Thêm tiêu đề mới:
       - Khóa (*Key*): `X-API-Key`
       - Văn bản (*Text*): dán giá trị `API_KEY`
     - **Nội dung yêu cầu** (*Request Body*): **`JSON`** → Thêm trường mới (**Văn bản** / *Text*):
       - Khóa (*Key*): `url`
       - Văn bản (*Text*): chọn biến **`Mục từ danh sách`** (*Item from List*)
4. **Nếu** (*If*)
   - Chạm vào biến **`Nội dung của URL`** (*Contents of URL*) → chạm thêm lần nữa để chọn thuộc tính **Kích thước tệp** (*File Size*).
   - Điều kiện: **lớn hơn** (*is greater than*) → nhập **`2`** (**KB**). *(JSON lỗi của server luôn < 1 KB, còn video MP4 luôn >> 2 KB — chính xác 100% trên mọi phiên bản/ngôn ngữ iOS!)*
5. *(Bên trong nhánh **Nếu** / If)*:
   - **Đặt tên** (*Set Name*): đặt tên **`Nội dung của URL`** thành **`video.mp4`** *(mở mũi tên `>`, tắt "Không bao gồm phần mở rộng tệp" để chắc chắn giữ đuôi `.mp4`)*.
   - **Lưu vào album ảnh** (*Save to Photo Album*): lưu **`Mục đã đổi tên`** (*Renamed Item*) vào **Gần đây** (*Recents*).
   - **Hiển thị thông báo** (*Show Notification*): `Đã lưu video vào Ảnh!`
6. *(Bên trong nhánh **Nếu không** / Otherwise — hiển thị thông báo lỗi rõ ràng)*:
   - **Lấy giá trị từ điển** (*Get Dictionary Value*): lấy **Giá trị** (*Value*) cho khóa **`error`** trong **`Nội dung của URL`** (*Contents of URL*).
   - **Hiển thị cảnh báo** (*Show Alert*): nội dung chọn biến **`Giá trị từ điển`** (*Dictionary Value*).
7. **Kết thúc Nếu** (*End If*).

### Cách dùng trên iPhone
- **Cách 1 (Nhanh nhất)**: Xem video trên TikTok hoặc Facebook → bấm **Chia sẻ (Share)** → **Thêm (More)** → chọn **Tải Video FB / TikTok** → đợi vài giây là video tự lưu vào **Ảnh**.
- **Cách 2**: Copy link video → bấm trực tiếp phím tắt trên Màn hình chính (hoặc gán vào nút Action / Chạm mặt sau iPhone).

---

## 5. Bảo trì & xử lý tình huống thực tế

### Tự động cập nhật `yt-dlp` liên tục (0 USD bằng GitHub Actions)

Project đã tích hợp sẵn workflow [.github/workflows/auto-update-ytdlp.yml](.github/workflows/auto-update-ytdlp.yml):
- **Chạy tự động lúc 03:00 sáng mỗi ngày (giờ VN)**: tự so sánh `yt_dlp_pkg_version` từ `/health` của Lambda với bản mới nhất trên PyPI. Nếu chưa có bản mới thì dừng ngay sau ~5 giây; nếu có bản mới sẽ tự build lại `function.zip` (`arm64`) và cập nhật Lambda (~40 giây).
- **Chống GitHub tự tắt cron sau 60 ngày**: workflow tự ghi version vào file `.ytdlp-version` và commit về repo (với `stable`: mỗi lần có bản mới; với `nightly`: tối đa 1 commit mỗi 7 ngày để không spam; và luôn tự đẩy 1 commit keep-alive sau 45 ngày nếu chưa có thay đổi). Nhờ vậy chạy ổn định lâu dài trên **cả repo Public lẫn Private**.
- **Hỗ trợ kênh `nightly`**: đặt Repository Variable `YTDLP_CHANNEL=nightly` nếu muốn tự nhận bản vá lỗi FB/TikTok cập nhật hàng đêm của `yt-dlp`.
- **Nút bấm tay trên iPhone**: khi FB/TikTok đột ngột lỗi giữa ngày, mở app GitHub → tab **Actions** → chọn **Auto-update yt-dlp on AWS Lambda** → bấm **Run workflow** (có thể chọn `nightly`).

**Cách bật (chỉ làm 1 lần):**
1. Đẩy thư mục project lên một repo GitHub (Private hay Public đều miễn phí; Private có 2.000 phút/tháng, workflow này chỉ dùng ~5–10 phút/tháng).
2. Tạo 1 IAM User tối giản trên AWS chỉ cấp đúng 2 quyền cho duy nhất Lambda này:
   - `lambda:UpdateFunctionCode`
   - `lambda:GetFunctionConfiguration`
3. Vào GitHub Repo → **Settings → Secrets and variables → Actions**:
   - Thêm **Secrets**:
     - `AWS_ACCESS_KEY_ID`
     - `AWS_SECRET_ACCESS_KEY`
     - `LAMBDA_FUNCTION_URL` *(URL gốc của Lambda, vd `https://xxxx.lambda-url.ap-southeast-1.on.aws`, không có `/download`)*
   - *(Tùy chọn)* Thêm **Variables** nếu đổi giá trị mặc định: `AWS_REGION` (`ap-southeast-1`), `FUNCTION_NAME` (`ios-video-downloader`), `YTDLP_CHANNEL` (`stable` hoặc `nightly`).

### Hoặc cập nhật thủ công từ máy tính (1 lệnh, ~10 giây)
```bash
./scripts/update_ytdlp.sh
# Hoặc cập nhật lên bản nightly mới nhất mỗi đêm:
YTDLP_CHANNEL=nightly ./scripts/update_ytdlp.sh
```

### Khi Facebook yêu cầu đăng nhập hoặc chặn IP AWS
Một số video Facebook (Reels, nhóm kín, bài giới hạn tuổi hoặc khi IP AWS bị rate-limit) cần cookies đăng nhập:
1. Dùng extension trình duyệt (ví dụ *Get cookies.txt LOCALLY*) trên tài khoản phụ/tài khoản của bạn để xuất file `cookies.txt` (chỉ cần giữ các dòng `.facebook.com`).
2. Nén & mã hóa thành `COOKIES_B64`:
   ```bash
   chmod +x scripts/encode_cookies.sh
   ./scripts/encode_cookies.sh cookies.txt
   ```
3. Dán chuỗi kết quả vào dòng `COOKIES_B64=...` trong file `.env`, sau đó chạy lại:
   ```bash
   ./scripts/deploy_lambda.sh
   ```

### Chạy thử cục bộ (Local) hoặc trên VPS Docker
Cùng một codebase có thể chạy local để test hoặc đưa lên VPS bất kỳ:
```bash
# Chạy local với uv
API_KEY=dev-secret uv run uvicorn app.main:app --reload --port 8080

# Hoặc chạy bằng Docker (VPS)
docker build -t ios-video-downloader .
docker run -d --restart unless-stopped -p 8080:8080 \
  -e API_KEY="your-secret-key" \
  ios-video-downloader
```

### Chạy bộ test tự động
```bash
uv run pytest -v
```

### Xóa toàn bộ tài nguyên trên AWS (nếu không dùng nữa)
```bash
./scripts/destroy_lambda.sh
```

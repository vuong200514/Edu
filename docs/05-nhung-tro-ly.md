# 05 · Dùng chung Docker Core và nhúng trợ lý vào web, app

**Đưa một tệp DDL cho Core 1.4.1.** Sau khi [cài thư viện](#thêm-doanh-nghiệp-từ-ddl) và [cấu hình mô hình](#phân-tích-và-trả-lời-bằng-python), thay `FILE` bằng đường dẫn tệp SQL của bạn.

```powershell
python -m assistant_core.onboard analyze --schema FILE
```

Bạn có thể bắt đầu mà chưa biết hệ quản trị. Core đọc nội dung, đối chiếu cấu hình kết nối nếu có và chỉ yêu cầu xác nhận khi các cách đọc dẫn tới kết quả khác nhau. Lưu đường dẫn `--state` mà CLI in ra để trả lời và tạo cấu hình. Để [chỉ xem cấu trúc ngoại tuyến](#đọc-ddl-và-duyệt-chỉ-tiêu), dùng `schema_import inspect`.

**Đóng gói Core một lần. Mỗi doanh nghiệp chạy một bản từ cùng image**, với cấu hình dữ liệu, khóa công khai, tài khoản đọc và lịch sử riêng. Khi đổi ngành trong phạm vi nguồn và phép tính đã hỗ trợ, bạn thay cấu hình và nối quyền của ứng dụng hiện có, không cần sửa mã Core.

1. [Thêm doanh nghiệp từ DDL](#thêm-doanh-nghiệp-từ-ddl) với Core 1.4.1 và SDK Lite 1.1.0. Chạy mẫu nhà máy với mô hình mô phỏng, rồi phân tích schema của bạn.
2. [Thử một câu hỏi trên hai cơ sở dữ liệu](#thử-một-câu-hỏi-trên-hai-cơ-sở-dữ-liệu) của cửa hàng và đơn vị vận chuyển.
3. [Chạy thử trên web](#chạy-mẫu-cục-bộ) với dữ liệu bán lẻ và giáo dục. Không cần khóa API mô hình.
4. [Đọc DDL và duyệt chỉ tiêu](#đọc-ddl-và-duyệt-chỉ-tiêu) của doanh nghiệp. Thử ngay với [bảng vận đơn](../examples/onboarding/schema.sql) có tên cột tiếng Việt.
5. [Chạy Core riêng](#chạy-core-riêng) rồi [gắn SDK vào FastAPI](#tích-hợp-backend-python). Web và app gọi cùng backend qua [widget web](#nhúng-web) hoặc [WebView](#nhúng-ứng-dụng).

Web và app giữ luồng đăng nhập hiện tại. Backend lấy quyền mỗi lượt, SDK ký vé và gửi đến Core nội bộ. Core kiểm tra vé, lọc theo doanh nghiệp và quyền rồi truy vấn nguồn chỉ đọc. Chỉ backend giữ khóa ký. Các bước dưới đây dùng bộ truy vấn của Core, độc lập với demo MCP giáo dục.

## Thêm doanh nghiệp từ DDL

**Thử trước với dữ liệu nhà máy giả lập.** Chạy PowerShell ở thư mục gốc bộ cài, Python 3.10 trở lên. [Bài kiểm tra](../examples/automatic/test_flow.py) tự tạo mô hình mô phỏng trên máy, khóa và dữ liệu SQLite tạm. Bạn không cần tài khoản API hoặc Docker.

```powershell
python -m pip install -r docker/requirements.txt ./sdk
python -B -m unittest -v examples.automatic.test_flow
```

Trong [schema mẫu](../examples/automatic/schema.sql), một dòng `production_runs` ghi sản lượng, chi phí gộp và chi phí ròng. Khi hỏi **“Sản lượng và chi phí theo nhà máy”**, chỉ tên cột chưa đủ để biết cần cộng khoản nào. Bài kiểm tra chọn chi phí ròng, biên dịch cấu hình rồi đối chiếu báo cáo theo quyền. Quản lý thấy An Phú có 50 sản phẩm và 175.000 đ chi phí ròng, Bình Minh có 40 sản phẩm và 180.000 đ. Nhân viên chỉ được xem sản lượng sẽ không thấy chi phí.

### Phân tích và trả lời bằng Python

Để dùng mô hình thật, mở cửa sổ PowerShell riêng và chọn máy chủ hỗ trợ Chat Completions với `response_format` kiểu `json_object`. Thay model và URL ví dụ, cấp `MY_LLM_API_KEY` qua môi trường bảo mật. Công cụ che một số tên cột nhạy cảm theo mẫu. Rà soát cả tên cột và tên bảng trước khi gửi vì bộ lọc có thể bỏ sót. Mô hình nhận siêu dữ liệu gồm mã nguồn, loại cơ sở dữ liệu, tên bảng, cột, kiểu và khóa. Công cụ đọc tệp DDL cục bộ, không kết nối cơ sở dữ liệu hay gửi các dòng dữ liệu cho mô hình.

```powershell
$env:ASSISTANT_MODEL = 'small-instruct'
$env:ASSISTANT_LLM_URL = 'https://llm.example.org/v1/chat/completions'
$env:ASSISTANT_LLM_KEY = $env:MY_LLM_API_KEY
if (-not $env:ASSISTANT_LLM_KEY) { throw 'Chưa cấp khóa API cho mô hình' }
$dir = './data/assistant/works-a'
New-Item -ItemType Directory -Force -Path "$dir/public" | Out-Null
python -m assistant_core.onboard analyze --schema examples/automatic/schema.sql --profile examples/automatic/profile.json --state "$dir/review"
```

Ở đây `--profile` cho biết mã nguồn `plant` và tên tệp `plant.sqlite`. Ví dụ đặt `--state` để các lệnh sau dùng chung một đường dẫn dễ nhớ. Nếu bỏ tùy chọn này, thay `"$dir/review"` ở các bước sau bằng đường dẫn CLI in ra.

Đọc công thức, bảng, cách nhóm, ngày và ý nghĩa từng dòng. Đề xuất có một phương án và không kèm câu hỏi được chọn sẵn. Nếu còn nghi vấn, dùng **mã và số thực tế** trên màn hình. Ví dụ `cost=2` chỉ đúng khi phương án 2 của `cost` là chi phí bạn muốn dùng. Có thể lặp `--choose` cho nhiều mã, chạy lại để sửa, hoặc chọn `0` để bỏ một chỉ tiêu kể cả khi đã chọn sẵn. Bỏ qua lệnh `answer` nếu không còn câu hỏi và mọi lựa chọn đều đúng.

```powershell
python -m assistant_core.onboard answer --state "$dir/review" --choose cost=2
```

Khi duyệt điểm trung bình, `AVG(score)` tính theo từng dòng có điểm. Một học sinh có ba điểm sẽ đóng góp ba lần. Nếu muốn mỗi học sinh có trọng số bằng nhau, bỏ đề xuất này và chuẩn bị dữ liệu mỗi học sinh một dòng cho kỳ cần tính. Nếu Core chỉ đề xuất nhóm theo mã vì bảng tra cứu thiếu thông tin doanh nghiệp hoặc khác phạm vi, hãy kiểm tra quyền và khóa nối trước khi dùng tên thay mã.

Sau khi trả lời đủ, kiểm tra [hồ sơ doanh nghiệp](../examples/automatic/profile.json) rồi tạo cấu hình ở đường dẫn mới. `answer` và `build` dùng dữ liệu đã lưu, không gọi mô hình.

```powershell
python -m assistant_core.onboard build --state "$dir/review" --profile examples/automatic/profile.json --out "$dir/public/config.json"
```

Lệnh này chỉ tạo cấu hình. Trước khi [chạy Core riêng](#chạy-core-riêng), đặt `public.pem` và `plant.sqlite` của mẫu cạnh `config.json`. Giữ khóa riêng ở backend. Kiểm tra tổng đã biết, người có ít quyền hơn và dữ liệu cùng mã nhà máy của doanh nghiệp khác. Ứng dụng có thể [hỏi theo từ khóa](#bật-mô-hình-nhỏ-tương-thích-openai) khi không cấp biến mô hình cho Core đang chạy.

### Thay mẫu bằng dữ liệu của doanh nghiệp

Xuất DDL UTF-8 chỉ gồm những bảng cần thiết, có `CREATE TABLE` và khóa. Nếu một đường dẫn có dấu cách, đặt cả đối số trong dấu nháy. Các lệnh sau minh họa từng cách nhập riêng.

```powershell
python -m assistant_core.onboard analyze --schema shop.sql
python -m assistant_core.onboard analyze --schema shop.sql --profile profile.json
python -m assistant_core.onboard analyze --schema shop=shop.sql --schema ops=ops.sql
```

- **Mã nguồn**. Một tệp đơn dùng `main` hoặc mã duy nhất trong `profile.sources`. Với nhiều nguồn, dùng `ID=FILE` và giữ các mã này trong hồ sơ.
- **Hệ quản trị**. Khi biết nguồn đích, có thể khai báo `sources.shop.source` là `sqlite`, `postgres`, `mysql` hoặc `clickhouse`. Core có thể nhận ra SQLite từ `database` có đuôi `.sqlite` hoặc `.sqlite3`. Nếu có sẵn cấu hình cho `analyze`, Core cũng đọc loại nguồn từ phần đầu địa chỉ `dsn` hoặc `url`. Có thể đặt `ASSISTANT_SHOP_DIALECT` cho `shop` hoặc `ASSISTANT_DB_DIALECT` cho `main`. Core không mở kết nối tới máy chủ dữ liệu. Khi `build`, chỉ dùng tên hệ quản trị và tên cơ sở dữ liệu trong hồ sơ, giữ thông tin đăng nhập bên ngoài.
- **Xác nhận khi cần**. Nếu các cách đọc khác nhau, chạy lại lệnh cho một nguồn với `--dialect postgres` hoặc chỉ rõ nguồn cần xác nhận, ví dụ `--schema shop=shop.sql --schema ops=mysql=ops.sql`. Nếu cấu trúc giống nhau, Core có thể phân tích dưới dạng `generic`. Đến bước `build` cần xác định hệ quản trị thật. Nếu có xung đột, kiểm tra DDL và hồ sơ rồi phân tích lại với thông tin đúng.
- **Ghi nhớ**. Mặc định, trạng thái ở `~/.assistant_core/onboard/` trong thư mục riêng theo mã nguồn và đường dẫn tệp. Chạy lại với cùng tệp và danh mục trong thư mục trạng thái đó để dùng lại hệ quản trị đã xác nhận, đề xuất và câu trả lời. Khi cấu trúc thay đổi, duyệt phiên bản mới. Nếu lần phân tích mới bị gián đoạn, chạy lại `analyze` với đúng tệp trước khi `answer` hoặc `build`. Nếu cần phân tích lại từ đầu hoặc dùng chung một đường dẫn tệp cho nhiều doanh nghiệp, chọn `--state` riêng. Giới hạn quyền truy cập và luôn giữ trạng thái ngoài `public`.

Sao chép `profile.json` của mẫu và sửa theo bảng dưới. Không đưa mật khẩu, khóa ký, khóa API hoặc quyền người dùng vào hồ sơ. `build` đối chiếu cấu hình với DDL và hồ sơ. Backend vẫn phải cấp `grants` từ phiên đăng nhập cho đúng mã tài nguyên đã tạo.

| Trường trong hồ sơ | Người quản trị cần kiểm tra |
|---|---|
| `tenant_id`, `issuer`, `audience`, `keys` | Khớp doanh nghiệp và SDK. `keys` ánh xạ `kid` đến tệp khóa công khai. |
| `sources.plant.source` | Có thể đặt tên hệ quản trị đích, ví dụ `sqlite`. Cần xác định được hệ quản trị khi `build`. |
| `sources.plant.database` | Đổi `plant` thành mã đã dùng ở `--schema`. Ghi tên tệp SQLite cạnh cấu hình hoặc tên cơ sở dữ liệu trên máy chủ. |
| `tenant_columns` trong từng nguồn | Chỉ rõ cột nhận diện doanh nghiệp cho mọi bảng được dùng, kể cả bảng tra cứu. Mẫu dùng `org` trên cả hai bảng. |
| `scope_columns` trong từng nguồn | Khai báo cột bắt buộc trong từng quyền của bảng gốc. Ví dụ `production_runs` dùng `factory_id`. Backend cấp mã nhà máy cụ thể cho từng người. |
| `column_domains` trong từng nguồn | Chỉ dùng chung một miền cho các cột đã xác nhận có cùng ý nghĩa và cách mã hóa. Mẫu gán `factories.factory_name` vào miền `factory`. |

Ví dụ trong bài kiểm tra, một quyền đọc chi phí là `{"resource":"cost","action":"read","scope":{"factory_id":[10,20]}}`. Mỗi quyền của chỉ tiêu này phải có `factory_id`. Không dùng đề xuất của mô hình làm danh sách quyền. Khi cần nhóm nhiều chỉ tiêu, kiểm tra miền chung trước khi triển khai.

### Mã doanh nghiệp

Giữ `tenant_id` ở dạng chuỗi trong hồ sơ, cấu hình, SDK và vé. Với cột số nguyên, dùng dạng thập phân chuẩn trong phạm vi số nguyên 64 bit có dấu. Ví dụ nếu `school_id` bằng 42 thì ghi `"tenant_id":"42"`. Các dạng `"042"`, `"+42"` và `42` dạng số JSON đều không hợp lệ cho trường hợp này. Nếu các mã `042` và `42` khác nhau, dùng cột chuỗi. Cột nhận diện doanh nghiệp trên các bảng nối với nhau phải cùng kiểu.

**Giới hạn khi phân tích.** Mỗi lượt gửi tối đa 16.000 ký tự JSON siêu dữ liệu, tối đa 32 lượt mô hình cho một lần phân tích. Mỗi cụm bảng liên kết bằng khóa ngoại phải vừa một lượt. Nếu vượt giới hạn, rút gọn DDL theo nghiệp vụ, giữ đủ bảng và khóa liên quan. Mỗi lần phân tích có thể phát sinh phí API.

DDL không thể tự xác định các quy tắc như loại đơn hủy, quy đổi tiền tệ, chọn ngày ghi nhận hay giá trị gộp và ròng. Mô hình có thể bỏ sót chỉ tiêu hoặc chọn sai cột. Nếu mọi phương án đều sai, chọn `0`. Chuẩn hóa số liệu trước, hoặc [khai báo thủ công](#cấu-hình-nhiều-nguồn) nếu cần. Công cụ tự động đề xuất `sum`, `avg`, `min`, `max`, `count`, `count_distinct`. Việc ghép bảng cần khóa ngoại rõ ràng trong cùng nguồn. Nếu có nhiều đường nối được đưa ra, xem đúng cặp khóa trước khi chọn.

### Chạy ba lệnh trong Docker

Dùng cách này thay cho ba lệnh Python ở trên. Đặt ba biến mô hình như ví dụ PowerShell. Với Docker Compose 2.30 trở lên, chạy ở thư mục gốc bộ cài. Dùng tag mặc định và cùng thư mục `/work/review` trên ổ đĩa đã gắn cho cả ba lệnh. Nhờ vậy, `docker run --rm` xóa container xong vẫn giữ các lựa chọn trên máy.

```powershell
$env:ASSISTANT_TAG = '1.4.1-local'
docker compose -f compose.assistant.yaml build core
$image = "assistant-core:$env:ASSISTANT_TAG"
$sample = (Resolve-Path 'examples/automatic').Path
$work = (New-Item -ItemType Directory -Force -Path './data/assistant/works-docker').FullName
New-Item -ItemType Directory -Force -Path "$work/public" | Out-Null
$mounts = @('--mount', "type=bind,source=$sample,target=/sample,readonly",
            '--mount', "type=bind,source=$work,target=/work")
docker run --rm --network bridge @mounts -e ASSISTANT_MODEL -e ASSISTANT_LLM_URL -e ASSISTANT_LLM_KEY $image python -m assistant_core.onboard analyze --schema /sample/schema.sql --profile /sample/profile.json --state /work/review
```

Nếu có câu hỏi, thay `cost=2` theo màn hình và trả lời hết trước khi chạy `build`. Tệp đầu ra trên máy là `$work/public/config.json`.

```powershell
docker run --rm --network none @mounts $image python -m assistant_core.onboard answer --state /work/review --choose cost=2
docker run --rm --network none @mounts $image python -m assistant_core.onboard build --state /work/review --profile /sample/profile.json --out /work/public/config.json
```

Khi chưa có bộ nhớ đệm, `analyze` cần kết nối đến máy chủ mô hình. Dùng URL HTTPS truy cập được từ container. `localhost` trong container là chính container đó. Nếu dùng máy chủ HTTP chỉ nghe trên `127.0.0.1` của máy thật, chạy `analyze` bằng Python trên máy đó. Thư mục làm việc phải cho phép UID `10001` ghi. Chỉ gắn `public` vào dịch vụ Core, để hồ sơ, trạng thái và khóa riêng ở ngoài.

## Thử một câu hỏi trên hai cơ sở dữ liệu

Hỏi **“Doanh thu và phí vận chuyển theo khu vực”**. Ví dụ này dùng hai tệp SQLite. Chạy PowerShell ở thư mục gốc bộ cài với Python 3.10 trở lên. Bài kiểm tra tự tạo hai nguồn dữ liệu mẫu, khóa và quyền tạm. Bạn có thể thử trước khi cài Docker hoặc cấu hình mô hình.

```powershell
python -m pip install -r docker/requirements.txt ./sdk
python -B -m unittest examples.federated.test_flow
```

Bài kiểm tra đối chiếu kết quả sau. Dấu `—` nghĩa là nguồn đó không trả số liệu cho khu vực trong phạm vi được cấp. Giá trị 0 vẫn hiển thị là 0.

| Khu vực | Doanh thu (đ) | Phí vận chuyển (đ) |
|---|---:|---:|
| Bắc | 300.000 | 50.000 |
| Nam | — | 16.000 |
| Trung | 90.000 | — |

1. Trong [nguồn bán hàng](../examples/federated/shop.sql), Core nối `orders` với `stores` để tìm khu vực, giới hạn cửa hàng theo quyền rồi cộng doanh thu.
2. Trong [nguồn vận chuyển](../examples/federated/ops.sql), Core nối `parcels` với `hubs`, áp quyền kho và cộng phí riêng.
3. Core ghép hai bảng tổng hợp theo khu vực đã được xác nhận là cùng một khái niệm ở cả hai nguồn. Đơn hàng và kiện hàng không bị nhân lên khi một khu vực có nhiều bản ghi ở cả hai bên.

Xem [cách tạo cấu hình nhiều nguồn](#cấu-hình-nhiều-nguồn) để thay dữ liệu mẫu. Nếu chỉ dùng một nguồn và một bảng cho mỗi chỉ tiêu, có thể dùng tiếp [quy trình đơn giản](#đọc-ddl-và-duyệt-chỉ-tiêu).

## Chạy mẫu cục bộ

Chạy các lệnh PowerShell từ thư mục gốc dự án, với Python 3.10 trở lên và Docker Compose 2.30.0 trở lên. Dùng cửa sổ mới để tránh dùng lại biến kết nối của doanh nghiệp khác. Image mặc định là `assistant-core:1.4.1-local`. Cổng 8921 là web có backend mẫu. Cổng 8911 là Core. API chat của Core yêu cầu vé do backend ký. Bộ mẫu tạo khóa riêng trong `data/assistant/retail/private.pem` và chỉ mount thư mục `public` vào container.

```powershell
python -m pip install -r docker/requirements.txt ./sdk
python -m examples.prepare
docker compose -p assistant-retail -f compose.assistant.yaml up --build -d --wait
python -m uvicorn examples.host:create --factory --host 127.0.0.1 --port 8921
```

Mở [bán lẻ](http://127.0.0.1:8921/), chọn **Hỏi trợ lý**. Hỏi “Doanh thu theo chi nhánh” để xem HN 20 triệu và HP 12 triệu. “Tồn kho tại HN” trả 85 sản phẩm. “Chi nhánh nào tốt nhất?” yêu cầu chọn chỉ tiêu. Máy chủ mẫu cấp quyền cố định và chỉ dành cho localhost.

Chạy thêm [giáo dục](http://127.0.0.1:8922/) trong một cửa sổ PowerShell riêng. “Sĩ số lớp 6A” trả hai học sinh dù có bốn bản ghi điểm. Hai bản dùng cùng image và volume lịch sử riêng.

```powershell
$env:ASSISTANT_PUBLIC_DIR='./data/assistant/education/public'
$env:ASSISTANT_PORT='8912'
$env:SAMPLE_INDUSTRY='education'
$env:SAMPLE_CORE='http://127.0.0.1:8912'
docker compose -p assistant-education -f compose.assistant.yaml up --no-build -d --wait
python -m uvicorn examples.host:create --factory --host 127.0.0.1 --port 8922
```

Để dừng, nhấn Ctrl+C trong mỗi cửa sổ chạy host và chạy `docker compose -p assistant-retail -f compose.assistant.yaml stop` hoặc thay tên project bằng `assistant-education`. Volume được giữ lại.

## Cấu hình nhiều nguồn

Dùng [mapping của hai nguồn](../examples/federated/mapping.json) làm mẫu. Lệnh `federate` đọc các tệp DDL, tìm đường nối cho từng chiều cần tra cứu và tạo một cấu hình. Chạy từ thư mục gốc, ghi vào đường dẫn mới. Nếu muốn **chạy luôn mẫu bằng Docker**, bỏ qua khối lệnh dưới và chuyển tới [bước tạo dữ liệu mẫu](#chạy-mẫu-hai-nguồn-trong-docker). Bước đó gọi cùng lệnh `federate`.

```powershell
$dir = './data/assistant/federated'
New-Item -ItemType Directory -Force -Path "$dir/public" | Out-Null
python -m assistant_core.schema_import federate --mapping examples/federated/mapping.json --out "$dir/public/config.json"
```

### Khi thay bằng schema của bạn

1. Trong `sources`, đặt mã riêng cho từng nguồn, ví dụ `shop` và `ops`. Có thể bỏ `source` nếu DDL hoặc thông tin kết nối xác định được hệ quản trị. Nếu chưa rõ, đặt `source` cho nguồn đó. Trường `ddl` là đường dẫn tệp SQL tính từ vị trí `mapping.json`, `database` là tên cơ sở dữ liệu hoặc tên tệp SQLite. Tệp SQL cần khai báo rõ bảng, cột và khóa. Lệnh này chỉ phân tích tệp, không chạy SQL trên nguồn.
2. Trong `resources`, chọn `source_id`, bảng gốc `table`, cột doanh nghiệp `tenant_column`, các chiều trực tiếp `dimensions` và cách tính chỉ tiêu. Ví dụ `sales` lấy `amount` từ `shop.orders` theo mã `store_code`. Khai báo cột doanh nghiệp của từng bảng được nối tại `sources.shop.tenant_columns`, ví dụ `{"stores":"org"}`.
3. Với chiều nằm ở bảng khác, dùng `lookups` để chỉ đích. Ví dụ `"lookups":{"zone":{"table":"stores","column":"zone"}}`. Core tự tìm đường từ `orders` qua khóa ngoại về khóa chính hoặc khóa duy nhất của `stores`. Phải khai báo đủ các cột khóa ghép, kể cả `org` khi đó là một phần của khóa.
4. Khi cả hai nguồn dùng cùng mã khu vực, đặt `"dimension_domains":{"zone":"region"}` và `"dimension_labels":{"zone":"Khu vực"}` trên cả hai chỉ tiêu. Chỉ dùng chung miền khi đơn vị nghiệp vụ xác nhận hai bộ mã mang cùng ý nghĩa. Nếu một bên ghi `Bắc`, bên kia ghi `MB`, chuẩn hóa dữ liệu trước khi ghép.
5. Kiểm tra `issuer`, `audience`, `tenant_id` và `keys` cùng backend. Xem lại `resources.*.lookups.*.path` trong `config.json` để đối chiếu các cặp cột nối. Đặt khóa công khai và tệp SQLite cạnh cấu hình. Khi dùng máy chủ dữ liệu, cấu hình [tài khoản đọc cho từng nguồn](#kết-nối-từng-nguồn-mạng).

`federate` nhận `sources` ở cấp gốc, kể cả khi chỉ có một nguồn cần nối bảng hoặc hỏi nhiều KPI. Mã nguồn dài 1–32 ký tự, bắt đầu bằng chữ thường ASCII, phần còn lại gồm chữ thường ASCII, chữ số hoặc `_`. Mã `db` được dành riêng cho cấu hình một nguồn. Đặt các tệp DDL UTF-8 trong thư mục chứa mapping hoặc thư mục con. Đường dẫn SQLite trong `database` tính từ **thư mục chứa `config.json`** khi chạy.

Đường nối phải duy nhất, từ 1 đến 4 bước theo chiều nhiều về một. Khai báo `tenant_columns` cho cả các bảng trung gian. Nếu có hai đường nối hợp lệ, thiếu khóa, gặp chu kỳ hoặc cần nối một chiều với nhiều dòng, hãy chuẩn bị bảng đã chuẩn hóa. ClickHouse hỗ trợ chỉ tiêu trực tiếp và tổng hợp cùng nguồn khác. Công cụ không suy đường nối từ khóa ClickHouse.

### Chạy mẫu hai nguồn trong Docker

Chạy một lần từ thư mục gốc với Docker Compose 2.30.0 trở lên. Dùng thư mục mới, tách khỏi cấu hình của doanh nghiệp thật. Hàm [prepare](../examples/federated/test_flow.py) chạy `federate`, tạo khóa thử và nạp dữ liệu vào `shop.sqlite` cùng `ops.sqlite`. Khóa riêng nằm ngoài thư mục chia sẻ với Core.

```powershell
@"
from pathlib import Path
from cryptography.hazmat.primitives import serialization as fmt
from examples.federated.test_flow import prepare
root = Path('data/assistant/two-db-demo')
root.mkdir(parents=True, exist_ok=False)
config, key = prepare(root / 'public')
(root / 'private.pem').write_bytes(key.private_bytes(
    fmt.Encoding.PEM, fmt.PrivateFormat.PKCS8, fmt.NoEncryption()))
"@ | python -X utf8 -B -
if ($LASTEXITCODE) { throw 'Lỗi tạo dữ liệu mẫu' }
$env:ASSISTANT_PUBLIC_DIR = './data/assistant/two-db-demo/public'
$env:ASSISTANT_PORT = '8914'
docker compose -p assistant-two-db -f compose.assistant.yaml up --build -d --wait
Invoke-RestMethod 'http://127.0.0.1:8914/healthz'
```

Gửi câu hỏi mẫu qua SDK Lite từ cùng cửa sổ. Người quản lý có quyền đọc `sales` tại `HN`, `DN` và `freight` tại kho `10`, `20`. Mã kho là số nguyên. Ứng dụng thật phải xác định lại quyền từ phiên đăng nhập.

```powershell
@"
import asyncio, json
from pathlib import Path
from assistant_lite import Assistant, Chat
from examples.federated.test_flow import GRANTS, QUESTION
sdk = Assistant(
    resolve_access=lambda user: dict(sub=user, tenant_id='retail-a', grants=GRANTS),
    tenant_id='retail-a', issuer='retail-backend', audience='assistant-core', kid='sample',
    private_key=Path('data/assistant/two-db-demo/private.pem').read_bytes(),
    core_url='http://127.0.0.1:8914',
)
reply = asyncio.run(sdk.chat('manager', Chat(message=QUESTION, session_id='demo', stream=False)))
print(json.loads(reply.body)['table'])
"@ | python -X utf8 -B -
```

Đối chiếu bảng ở đầu bài. Để dừng, chạy `docker compose -p assistant-two-db -f compose.assistant.yaml stop`.

## Đọc DDL và duyệt chỉ tiêu

Dùng môi trường Python đã cài ở trên. Với mẫu logistics, chạy các lệnh sau trong thư mục dự án. Đường dẫn đầu ra phải mới vì CLI từ chối ghi đè. Lệnh cuối kiểm tra toàn bộ luồng với khóa và dữ liệu tạm, không cần Docker.

```powershell
$ddl = 'examples/onboarding/schema.sql'
$dir = './data/assistant/logistics'
New-Item -ItemType Directory -Force -Path "$dir/public" | Out-Null
python -m assistant_core.schema_import inspect $ddl --out "$dir/catalog.json"
python -m assistant_core.schema_import draft $ddl --out "$dir/mapping.json"
python -m assistant_core.schema_import build $ddl --mapping examples/onboarding/mapping.json --out "$dir/public/config.json"
python -B -m unittest examples.onboarding.test_flow
```

`inspect` đọc cấu trúc bảng, kiểu cột và các khóa khai báo trong DDL. `draft` tạo bản nháp để chỉnh. Lệnh `build` trên dùng [bản đã duyệt](../examples/onboarding/mapping.json) thay cho bản nháp. CLI chạy ngoại tuyến, không thực thi tệp SQL, không tạo bảng hay nạp dữ liệu. Riêng [bài kiểm tra](../examples/onboarding/test_flow.py) tự tạo dữ liệu để đối chiếu. “Tổng phí vận chuyển” phải là 125.000 đ. “Phí vận chuyển theo kho” trả HN 75.000 và HP 50.000, không có kho DN hoặc dữ liệu của doanh nghiệp khác.

**Khi thay bằng DDL của bạn**, tạo thư mục mới, trỏ `$ddl` tới tệp UTF-8 có `CREATE TABLE` khai báo cột rõ ràng và chạy `inspect`, `draft`. Khi các cách đọc tương đương, `inspect` có thể trả `dialect` là `generic` và `draft` để bạn bổ sung `source`. Nếu các cách đọc khác nhau, thêm `--dialect` với hệ quản trị đúng vào lệnh cần xác nhận. Sau khi duyệt `$dir/mapping.json`, chạy `build` với `--mapping "$dir/mapping.json"`. `build` cần xác định được nguồn thực từ DDL, `source` trong mapping hoặc `--dialect`. Chỉ đưa những tài nguyên được phép cung cấp vào cấu hình.

| Phần cần duyệt trong `mapping.json` | Cách điền |
|---|---|
| Doanh nghiệp và vé | `tenant_id` là giá trị nhận diện doanh nghiệp trong dữ liệu. `issuer`, `audience` và tên khóa `kid` trong `keys` phải khớp SDK. `source` là `sqlite`, `postgres`, `mysql` hoặc `clickhouse`. Nếu có `--dialect`, hai giá trị phải khớp. |
| Bảng và cột | Đặt mã ổn định như `shipping_fees` dưới `resources`. Chép đúng `table` và `schema_name` nếu có từ catalog. `tenant_column` là tên cột kiểu chuỗi hoặc số nguyên, ví dụ `Mã doanh nghiệp`. Giữ `tenant_id` ở dạng chuỗi như [hướng dẫn phía trên](#mã-doanh-nghiệp). |
| Ý nghĩa từng dòng | Ghi vào `grain`, ví dụ mỗi dòng là một vận đơn. Nếu một vận đơn có nhiều dòng hàng cùng lặp phí, cần chuẩn hóa trước khi cộng để tránh tính trùng. |
| Phép đo | Chọn cột `value` và `metric`. Dùng `sum`, `avg`, `min`, `max` với số, `count` hoặc `count_distinct` để đếm, `document` để đọc nội dung văn bản. Đặt `label` và `unit` phù hợp. |
| Quyền và nhóm dữ liệu | `dimensions` là danh sách cột chuỗi hoặc số nguyên, có ít nhất một cột. Mặc định các chiều này đều dùng được để lọc và nhóm. Có thể đặt `columns` chỉ gồm `value` và các chiều cho phép người dùng hỏi, giữ các chiều còn lại cho kiểm tra quyền. |
| Cách hỏi và kỳ | Đặt `keywords` theo cách nhân viên gọi chỉ tiêu. Ví dụ `dimension_labels` ánh xạ `Mã kho` thành `Kho` để hỏi “theo kho”. Nếu dùng “kỳ này” hoặc “kỳ trước”, chỉ định `date_column`. |

Tên bảng và cột có thể chứa chữ tiếng Việt, chữ số, khoảng trắng và dấu gạch dưới. Tách `schema_name` khỏi `table`. Dùng mã tài nguyên ASCII như `shipping_fees` khi cấp quyền. CLI đối chiếu tên và kiểu với DDL. Người phụ trách nghiệp vụ vẫn cần kiểm tra số liệu và xác nhận ai được xem từng kho.

## Chạy Core riêng

Tạo một thư mục `public` riêng chứa `config.json` và khóa công khai PEM khớp `keys`, ví dụ `public.pem`. `public` là tên thư mục chỉ đọc của Core, **không phục vụ thư mục này trên web**. Backend giữ khóa RSA riêng từ 2.048 bit, ký bằng RS256. Với SQLite, đặt thêm tệp dữ liệu tại đây. Với cơ sở dữ liệu mạng, cấp tài khoản chỉ có quyền đọc trên các bảng hoặc view cần thiết.

**Chỉ cho mẫu logistics**, có thể tạo khóa thử và dữ liệu giả trên đĩa sau lệnh `build` ở trên. Chạy một lần trong cùng cửa sổ PowerShell. Bỏ qua khối này khi dùng nguồn thật.

```powershell
@"
from pathlib import Path
from cryptography.hazmat.primitives import serialization as fmt
from cryptography.hazmat.primitives.asymmetric import rsa
from examples.onboarding.test_flow import seed_database
root = Path('data/assistant/logistics')
private = root / 'private.pem'
public = root / 'public' / 'public.pem'
db = root / 'public' / 'sample.sqlite'
if any(p.exists() for p in (private, public, db)):
    raise SystemExit('Sample files already exist')
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
private.write_bytes(key.private_bytes(fmt.Encoding.PEM, fmt.PrivateFormat.PKCS8, fmt.NoEncryption()))
public.write_bytes(key.public_key().public_bytes(fmt.Encoding.PEM, fmt.PublicFormat.SubjectPublicKeyInfo))
seed_database(db)
"@ | python -
```

Nếu chưa có image từ mẫu bán lẻ, chạy `docker compose -f compose.assistant.yaml build core` một lần. Giữ nguyên `ASSISTANT_TAG` khi dùng lại image. Mỗi doanh nghiệp dùng tên project `-p`, cổng và thư mục khác nhau để tách cả volume lịch sử. Nếu dùng PostgreSQL, MySQL hoặc ClickHouse, [đặt biến kết nối](#dùng-cơ-sở-dữ-liệu-mạng) trước bước `up`.

```powershell
$env:ASSISTANT_PUBLIC_DIR = './data/assistant/logistics/public'
$env:ASSISTANT_PORT = '8913'
$env:ASSISTANT_DB = '/config/sample.sqlite'
docker compose -p assistant-logistics -f compose.assistant.yaml up --no-build -d --wait
Invoke-RestMethod 'http://127.0.0.1:8913/healthz'
```

Kết quả `ready = True` cho biết Core đọc được cấu hình, khóa và các cột trong nguồn. Chạy `docker compose -p assistant-logistics -f compose.assistant.yaml logs --tail 50 core` để xem lỗi khởi động. Nếu đổi tệp cấu hình, khởi tạo lại container bằng `up --no-build --force-recreate -d --wait` với cùng project và môi trường. Dùng `stop` để dừng, giữ lại lịch sử.

### Kết nối từng nguồn mạng

Với `sources`, mỗi nguồn PostgreSQL, MySQL hoặc ClickHouse có một tài khoản chỉ đọc riêng. `database` trong mapping là tên cơ sở dữ liệu. Dùng tiền tố `ASSISTANT_<ID>_` với mã nguồn viết hoa. Ví dụ, nếu chuyển `shop` sang `postgres` và `ops` sang `mysql`, hãy cập nhật DDL, cấu hình và thông tin kết nối tương ứng. Mẫu SQLite ban đầu không cần các biến này.

Đặt các biến trong tệp riêng cho project. Với `-p assistant-two-db`, Compose mặc định đọc `./data/assistant/assistant-two-db/sources.env`. Để chọn tệp khác, đặt `$env:ASSISTANT_SOURCES_ENV_FILE = './data/assistant/two-db-demo/sources.env'` trước lệnh `up`. Dùng mẫu dưới đây và thay hai giá trị trong dấu `<...>` bằng mật khẩu từ công cụ quản lý bí mật của đơn vị.

```dotenv
ASSISTANT_SHOP_HOST=pg.example.org
ASSISTANT_SHOP_PORT=5432
ASSISTANT_SHOP_USER=shop_reader
ASSISTANT_SHOP_PASSWORD=<mat-khau-shop>
ASSISTANT_SHOP_TLS=1
ASSISTANT_SHOP_CA=/config/pg-ca.pem
ASSISTANT_OPS_HOST=mysql.example.org
ASSISTANT_OPS_PORT=3306
ASSISTANT_OPS_USER=ops_reader
ASSISTANT_OPS_PASSWORD=<mat-khau-ops>
ASSISTANT_OPS_TLS=1
```

Compose 2.30.0 trở lên đọc `format: raw` nên ký tự `$` và dấu nháy trong giá trị được giữ nguyên. Mỗi dòng ghi `TÊN=giá_trị`, không thêm dấu nháy bao quanh. Giới hạn quyền đọc tệp, để ngoài `public`, không đưa vào Git và không dùng chung với `.env` của dự án. Tránh chia sẻ đầu ra Compose có chứa biến bí mật.

TLS mặc định bật. Đặt `ASSISTANT_<ID>_CA` khi cần chứng chỉ CA riêng. Chép chứng chỉ CA công khai vào thư mục mount `public`, dùng đường dẫn `/config/...` trong container. Với PostgreSQL, chỉ rõ CA để `verify-full` kiểm tra được cả chuỗi tin cậy và tên máy. Nếu bỏ `PORT`, PostgreSQL dùng 5432, MySQL dùng 3306, ClickHouse dùng cổng mặc định của driver theo TLS. Cấp quyền đọc cả bảng gốc và các bảng tra cứu.

### Dùng cơ sở dữ liệu mạng

Với cấu hình **một nguồn `source`** tạo bằng `schema_import build`, đặt các biến dưới đây **trước khi chạy Compose**, thay cho đường dẫn SQLite. Cấp mật khẩu qua môi trường triển khai, không ghi vào DDL, `mapping.json`, `config.json` hay trang web. Dùng tên máy chủ mà container truy cập được. `localhost` bên trong container trỏ về chính container đó.

| `source` trong cấu hình | Biến trên máy chạy [Compose](../compose.assistant.yaml) |
|---|---|
| `sqlite` | `ASSISTANT_DB` là đường dẫn trong container, mặc định `/config/sample.sqlite`. |
| `postgres`, `mysql` | `ASSISTANT_DB` là tên cơ sở dữ liệu. Đặt `ASSISTANT_DB_HOST`, `ASSISTANT_DB_USER`, `ASSISTANT_DB_PASSWORD`, `ASSISTANT_DB_TLS=1`. `ASSISTANT_DB_PORT` mặc định lần lượt là 5432 và 3306. |
| `clickhouse` | Đặt tên cơ sở dữ liệu trong `ASSISTANT_DB` cùng `ASSISTANT_CH_HOST`, `ASSISTANT_CH_USER`, `ASSISTANT_CH_PASSWORD`, `ASSISTANT_CH_TLS=1`. Compose chuyển bốn biến cuối thành `CH_HOST`, `CH_USER`, `CH_PASSWORD`, `CH_TLS` trong container. |

TLS bật mặc định. Để dùng CA riêng trên ba nguồn mạng, đặt chứng chỉ CA công khai `db-ca.pem` trong `ASSISTANT_PUBLIC_DIR` và đặt `$env:ASSISTANT_DB_CA = '/config/db-ca.pem'`. Với PostgreSQL, nên truyền rõ CA trong Docker để `verify-full` kiểm tra cả chuỗi chứng chỉ và tên máy chủ. Dùng tên máy trùng với chứng chỉ.

## Tích hợp backend Python

Cài `python -m pip install ./sdk` trong môi trường của ứng dụng và sao chép thư mục `widget` vào thư mục chạy backend. Xem [host FastAPI chạy được](../examples/host.py) để đối chiếu. Đoạn tích hợp dưới đây dùng cấu hình logistics ở trên. Ứng dụng cung cấp `app`, `require_active_user`, `verify_csrf` và `permissions_for` theo hệ thống đăng nhập và phân quyền hiện có.

```python
from pathlib import Path
from assistant_lite import Assistant

async def resolve_access(user):
    return {"tenant_id": user.company, "sub": str(user.id),
            "grants": await permissions_for(user)}

assistant = Assistant(
    resolve_access=resolve_access, tenant_id="logistics-a",
    issuer="logistics-backend", audience="assistant-core", kid="sample",
    private_key=Path("data/assistant/logistics/private.pem").read_bytes(),
    core_url="http://127.0.0.1:8913",
)
assistant.mount(app, current_user=require_active_user, verify_request=verify_csrf,
                widget_dir=Path("widget"))
```

`mount` đăng ký `POST /api/assistant/chat` cho cả hỏi đáp và lịch sử. `current_user` phải xác thực người dùng đang hoạt động. `verify_request` kiểm tra CSRF với cookie, trả `None` hoặc `True` khi hợp lệ, ném `HTTPException` khi sai. Với app dùng bearer, backend xác thực token của app. Nếu tự viết route, giữ các bước xác thực này rồi gọi `await assistant.chat(user, body)` với `body` thuộc `Chat | History`.

Ví dụ một phần tử trong danh sách do `permissions_for` trả về khi người này được xem cả hai kho.

```json
{"resource":"shipping_fees","action":"read","scope":{"Mã kho":["HN","HP"]}}
```

Các giá trị trong cùng một chiều kết hợp bằng **hoặc**. Các chiều trong cùng một quyền kết hợp bằng **và**. Nhiều quyền hợp theo từng nhóm nguyên vẹn. Mỗi quyền phải chứa đủ các cột trong `scope_columns` của chỉ tiêu. Nếu thiếu cột bắt buộc, Core từ chối vé. Chiều tùy chọn không có trong quyền sẽ không giới hạn thêm dữ liệu. Không nhận danh tính hoặc quyền do trình duyệt khai báo. Hãy thay khóa thử, `kid`, thông tin doanh nghiệp và URL Core khi triển khai thật.

## Nhúng web

Khi đã truyền `widget_dir`, SDK phục vụ bốn tệp của [widget](../widget/) tại `/widget/v1/`. Có thể bỏ tham số này nếu ứng dụng đã phục vụ các tệp tại đó. Đặt đoạn sau cuối `body` ở layout gốc sau đăng nhập. Backend phải cung cấp thẻ `meta` tên `csrf` chứa token của phiên. Widget gọi API cùng origin và chỉ lưu mã phiên vào `sessionStorage`. Tải lại cùng tab sẽ lấy tối đa 20 lượt gần nhất sau xác thực.

```html
<script src="/widget/v1/assistant.js"></script>
<script>
  const chat = Assistant.mount({
    endpoint: '/api/assistant/chat', title: 'Trợ lý', color: '#14508c',
    position: 'bottom-right', csrf: () => document.querySelector('meta[name=csrf]').content,
    suggestions: ['Tổng phí vận chuyển', 'Phí vận chuyển theo kho']
  })
</script>
```

`chat.open()` mở từ menu, `chat.close()` thu nhỏ. Dùng `launcher: false` khi đã có nút riêng. Gọi **`chat.destroy()` trước khi đổi tài khoản hoặc đăng xuất** rồi mount lại sau xác thực. Gọi tương tự khi nhận thông báo quyền đã đổi để xóa nội dung ngay. Backend kiểm tra quyền mỗi lượt, vé đang lưu hành còn hiệu lực tối đa 5 phút. Với proxy không hỗ trợ SSE, chọn `stream: false`.

Để mở chat **nguyên trang** thay cho nút nổi, truyền `container: document.getElementById('chat')`. Phần tử này cần có chiều cao, ví dụ `height: 100dvh`. Nút nổi mặc định ghi “Hỏi” kèm `title`, truyền `label` để đổi chữ.

Nút **Lịch sử** mở lại các cuộc trò chuyện cũ. Danh sách gồm tối đa 50 cuộc, nằm trong `localStorage` và chỉ hiện các cuộc có cùng `context` (người đang hỏi). Nội dung nằm ở server, server kiểm tra người đọc mỗi lần mở.

Truyền `theme: 'bold'` để có giao diện viền đậm, nền chấm giống trang chat đầy đủ. Khi đó `color` là màu nhấn, mặc định vàng. Không truyền thì dùng bản đơn giản. Các giá trị khác là `paper`, `day` và `night`. Truyền `themes: true` để người dùng tự đổi trong khung chat, lựa chọn được nhớ trên trình duyệt.

Ngoài `start`, `delta`, `table`, `done`, `error`, backend có thể gửi thêm ba sự kiện. `step` với `{"id": "...", "state": "running|done|error", "text": "..."}` thêm hoặc cập nhật một dòng trong danh sách bước. `status` với `{"text": "..."}` thay dòng “Đang xử lý…” trong lúc chờ. `choices` với `{"items": ["..."]}` hiện các lựa chọn để người dùng bấm. Câu trả lời hiển thị chữ đậm, danh sách, tiêu đề và bảng Markdown, không nhận HTML.

## Chat học vụ trên cổng riêng

[backend/widget_app.py](../backend/widget_app.py) đưa bộ hỏi đáp học vụ vào giao diện chat này. Đặt `WIDGET_PERSONA` và `WIDGET_API_KEY` trong `.env`, chuẩn bị ClickHouse như bản demo rồi chạy.

```powershell
python -m uvicorn backend.widget_app:app --host 127.0.0.1 --port 8010
```

Mở `http://127.0.0.1:8010/` để chat nguyên trang, `http://127.0.0.1:8010/nhung-thu` để xem nút nổi trên một trang mẫu.

**Khi đưa lên máy chủ, chạy `backend.widget_app`, không mở `backend.app` ra ngoài.** `backend.app` là trang demo, ai vào được cũng chọn được vai trò, lấy vé và đọc bảng gốc. Cổng riêng chỉ mở trang chat, tệp widget, một đường dẫn hỏi đáp và `GET /healthz`. Trình duyệt không nhận SQL, vé, tên mô hình hay khóa API.

- **Đăng nhập.** Hiện mọi người mở trang đều hỏi với vai trò `WIDGET_PERSONA`, và ai có đường dẫn cũng dùng được khóa AI. Trước khi mở công khai hoặc dùng dữ liệu thật, thay hàm `current_user` bằng đăng nhập của trang web trường.
- **Cùng tên miền.** Widget chỉ gọi API cùng origin với trang chứa nó. Để gắn vào trang trường, cho reverse proxy của trang đó chuyển `/widget/v1/` và `/api/assistant/chat` tới cổng này.
- **HTTPS.** Đặt sau reverse proxy có HTTPS, giữ nguyên `Host`, tắt buffering, và chạy uvicorn với `--proxy-headers --forwarded-allow-ips` là địa chỉ của proxy. Thiếu bước này, yêu cầu chat bị từ chối với mã 403.

## Nhúng ứng dụng

Dùng origin HTTPS tin cậy của ứng dụng, ví dụ `https://app.example.org`. Cả hai WebView tải `/widget/v1/index.html#native=1` tại origin này. Sao chép [AssistantPopup.kt](../mobile/android/AssistantPopup.kt) vào app Android có AndroidX WebKit và hỗ trợ `WEB_MESSAGE_LISTENER`, hoặc [AssistantPopup.swift](../mobile/ios/AssistantPopup.swift) vào app UIKit iOS 14 trở lên. Dùng một đối tượng cho mỗi tài khoản. Nối `open()` hoặc `open(from:)` với nút trong màn hình gốc. Đóng bằng `close()` và gọi `destroy()` khi đăng xuất hoặc hủy màn hình gốc.

```kotlin
val chat = AssistantPopup(activity, "https://app.example.org") { body, complete ->
    val call = api.postAssistant(body, complete)
    return@AssistantPopup { call.cancel() }
}
chat.open()
```

```swift
let chat = AssistantPopup(origin: URL(string: "https://app.example.org")!) { body, complete in
    let task = api.postAssistant(body, complete: complete)
    return { task.cancel() }
}
chat.open(from: rootController)
```

`api.postAssistant` là hàm ứng dụng cung cấp. Dùng HTTP client đã đăng nhập để gửi JSON đến đường dẫn cố định `/api/assistant/chat`. Trả JSON qua `complete` đúng một lần, trả `null` hoặc `nil` khi lỗi mạng và `{"denied":true,"message":"Cần đăng nhập lại"}` khi bị từ chối. Hai bộ nhúng native dùng JSON một lần. Web hỗ trợ cả JSON và SSE. Không truyền token vào JavaScript.

## Bật mô hình nhỏ tương thích OpenAI

Khi `ASSISTANT_MODEL` để trống, Core vẫn nhận câu hỏi theo từ khóa đã biên dịch. Riêng `onboard analyze` cần mô hình khi chưa có phân tích đã lưu. Muốn bật mô hình nhỏ, chọn một model có trên máy chủ của bạn, hỗ trợ Chat Completions và `response_format` kiểu `json_object`. Ví dụ này giả định máy chủ đặt tên model là `small-instruct`. Thay tên, URL và cấp khóa qua môi trường bảo mật của máy chạy Compose. Chạy trong cửa sổ đã cấu hình mẫu hai nguồn.

```powershell
$env:ASSISTANT_MODEL = 'small-instruct'
$env:ASSISTANT_LLM_URL = 'https://llm.example.org/v1/chat/completions'
$env:ASSISTANT_LLM_KEY = $env:MY_LLM_API_KEY
if (-not $env:ASSISTANT_LLM_KEY) { throw 'Chưa cấp khóa API cho mô hình' }
docker compose -p assistant-two-db -f compose.assistant.yaml up --no-build --force-recreate -d --wait
```

Dùng URL đầy đủ mà container truy cập được. Core yêu cầu HTTPS ngoài `localhost` và `127.0.0.1` của chính container. Đặt ba biến trên trong môi trường chạy Compose, tách khỏi `sources.env`. Để tắt mô hình, xóa ba biến khỏi môi trường rồi tạo lại container. Thử lại câu hỏi mẫu sau mỗi lần đổi.

Duyệt chính sách dữ liệu trước khi bật. Nhà cung cấp có thể nhận nguyên văn câu hỏi và danh mục chỉ tiêu được phép, tối đa 6 tài nguyên và 6.000 ký tự JSON cho danh mục. Với `sources`, mô hình đề xuất danh sách `items`, mỗi phần tử có mã chỉ tiêu `resource`, chiều nhóm `by`, bộ lọc `filters` và kỳ `when`. Core kiểm tra kế hoạch rồi tự tạo truy vấn. Với `sources`, nếu đề xuất thiếu chỉ tiêu hoặc khác điều kiện đã nhận diện, Core hỏi lại.

## Giới hạn và vận hành

- `source` dùng một chỉ tiêu mỗi lượt. `sources` cho phép hỏi tối đa 6 chỉ tiêu tổng hợp khác nhau cùng kỳ, dùng bộ lọc tương thích, không nhóm hoặc nhóm theo một chiều có cùng miền và kiểu. Hỏi riêng khi cần đọc `document`. CLI đọc `CREATE TABLE`, chưa suy cột từ `CREATE VIEW`.
- Với nhiều chỉ tiêu, Core dừng báo cáo nếu một nguồn lỗi hoặc kết quả vượt 100 nhóm. Thu hẹp phạm vi rồi thử lại. Các nguồn được đọc riêng nên có thể lệch thời điểm. Với một chỉ tiêu, bảng hiển thị tối đa 100 dòng và 3.000 ký tự mỗi ô.
- Với `count`, Core đếm các giá trị khác `NULL` trong `value`. `count_distinct` đếm các giá trị khác nhau và bỏ qua `NULL`. Dùng cột ngày hoặc thời gian cho các kỳ, SQLite có thể dùng chuỗi ISO `YYYY-MM-DD`. `period_start_day` từ 1 đến 28, `timezone` mặc định `Asia/Ho_Chi_Minh`.
- Giữ Core nội bộ. SDK yêu cầu HTTPS ngoài máy cục bộ. Tắt buffering SSE trên reverse proxy. Bảo vệ volume lịch sử, đặt thời hạn lưu và sao lưu. Khi nâng cấp, giữ image và cấu hình cũ để quay lui. Kiểm tra `GET /healthz`, một tổng đã biết và một trường hợp ngoài quyền sau mỗi lần đổi.

## Kiểm tra bộ cài

```powershell
python -B -m unittest discover -s assistant_core -t .
python -B -m unittest examples.automatic.test_flow
python -B -m unittest examples.federated.test_flow
python -B -m unittest examples.onboarding.test_flow
```

Khi hai host bán lẻ và giáo dục đang chạy, cài Playwright bằng `python -m pip install playwright` rồi `python -m playwright install chromium`. Chạy `python -m examples.check_widget` để thử hai kích thước màn hình và mô phỏng cầu nối di động. Cần biên dịch và chạy riêng khi nghiệm thu trên iOS và Android thật.

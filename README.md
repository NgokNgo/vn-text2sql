fork from : https://github.com/yenthanh18/Vietnamese-Text2SQL

# Vietnamese Text-to-SQL System

Hệ thống chuyển đổi câu hỏi ngôn ngữ tự nhiên tiếng Việt thành câu lệnh SQL và thực thi trực tiếp trên cơ sở dữ liệu, thông qua giao diện dòng lệnh (CLI).

Đồ án được xây dựng cho bài toán **Vietnamese Text-to-SQL**, sử dụng **Qwen2.5-Coder-3B-Instruct**, tinh chỉnh bằng **QLoRA**, kết hợp **giải mã ứng viên có ràng buộc lược đồ E3 (Schema-aware constrained candidate decoding)**.

Ứng dụng terminal cho phép người dùng lựa chọn cơ sở dữ liệu, nhập câu hỏi bằng tiếng Việt, sinh SQL, thực thi truy vấn và xem kết quả trực tiếp trên màn hình.

---

## 1. Kiến trúc hệ thống

Pipeline chính của hệ thống:

```text
Vietnamese Question
        ↓
Database Schema
        ↓
Qwen2.5-Coder-3B-Instruct + QLoRA
        ↓
E1 Greedy SQL Generation
        ↓
Schema Violation Detection
        ↓
E3 Schema-aware Constrained Candidate Decoding
        ↓
Schema Mapper
        ↓
SELECT-only Safety Check
        ↓
Spider SQLite
        ↓
Query Result
```

Kiến trúc ứng dụng terminal:

```text
cli.py
      ↓
backend.services.query_service
      ↓
Text-to-SQL Pipeline
      ↓
Schema Mapper
      ↓
Spider SQLite
```

---

## 2. Mô hình và phương pháp

### Qwen2.5-Coder-3B-Instruct

Hệ thống sử dụng **Qwen2.5-Coder-3B-Instruct** làm mô hình nền (Backbone LLM) cho nhiệm vụ sinh câu lệnh SQL từ câu hỏi tiếng Việt và thông tin lược đồ.

### QLoRA

Mô hình được tinh chỉnh bằng **QLoRA 4-bit** với cấu hình chính:

- Quantization: NF4 4-bit
- Double Quantization: enabled
- LoRA rank: `r = 16`
- LoRA alpha: `32`
- LoRA dropout: `0.05`
- Compute dtype: `float16`

Các module áp dụng LoRA:

```text
q_proj
k_proj
v_proj
o_proj
gate_proj
up_proj
down_proj
```

### E3 Schema-aware Constrained Candidate Decoding

E3 kiểm tra SQL được sinh bởi E1 (QLoRA). Khi phát hiện vi phạm lược đồ, hệ thống sinh nhiều SQL ứng viên bằng beam decoding, loại các ứng viên vi phạm lược đồ và lựa chọn ứng viên hợp lệ có điểm mô hình cao nhất.

E3 chỉ được kích hoạt khi SQL của E1 xuất hiện vi phạm lược đồ.

---

## 3. Kết quả thực nghiệm

Đánh giá được thực hiện trên **954 mẫu thuộc tập Dev của ViText2SQL**.

| Configuration | EM | SQL Validity | EA | SHR |
|---|---:|---:|---:|---:|
| E1 - QLoRA (greedy) | 50.94% | 88.99% | 63.94% | 4.09% |
| E3 - E1 + Constrained Decoding | *(đo lại sau khi train adapter `e1_qlora_final`)* | — | — | — |

Trong đó:

- **EM**: Exact Matching
- **EA**: Execution Accuracy
- **SQL Validity**: tỷ lệ SQL có thể thực thi
- **SHR**: Schema Hallucination Rate

> Ghi chú: cấu hình E2 (QLoRA + DEW) đã bị loại bỏ vì DEW phụ thuộc từ điển tĩnh và kém tổng quát trước các cách diễn đạt khác nhau. Hệ thống hiện dùng **E1 (QLoRA thuần) + E3 (constrained decoding)**.

---

## 4. Cấu trúc project

```text
Vietnamese-Text2SQL/
│
├── backend/
│   ├── services/
│   │   ├── model_runtime.py      # Nạp QLoRA adapter
│   │   ├── query_service.py      # Orchestration dùng chung cho CLI
│   │   ├── schema_mapper.py      # Ánh xạ tên tiếng Việt → tên vật lý
│   │   ├── spider_database.py    # Metadata + SELECT read-only
│   │   └── text2sql.py           # E1 → E3
│   ├── tests/
│   ├── config.py
│   └── __init__.py
│
├── database/
│   ├── schema.sql
│   └── seed.sql
│
├── evaluation/
│   └── final_metrics.json
│
├── nlp/
│   └── pipeline.py
│
├── notebook/
│   ├── train_e1.ipynb            # Huấn luyện QLoRA thuần (không DEW)
│   ├── training.ipynb
│   └── training e2_e3.ipynb
│
├── cli.py
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

---

## 5. Dữ liệu và mô hình

Dataset và model weights **không được lưu trực tiếp trong repository**.

Các thành phần cần chuẩn bị riêng gồm:

```text
data/
├── train.json
├── dev.json
├── test.json
└── tables.json
```

Spider databases:

```text
database/
└── spider/
    ├── database_1/
    │   └── database_1.sqlite
    ├── database_2/
    │   └── database_2.sqlite
    └── ...
```

QLoRA adapter:

```text
model/
└── e1_qlora_final/
    ├── adapter_config.json
    ├── adapter_model.safetensors
    └── tokenizer files
```

Các thư mục/file trên đã được loại khỏi Git bằng `.gitignore`.

---

## 6. Cài đặt

Tạo Python virtual environment:

```powershell
python -m venv .venv
```

Kích hoạt môi trường trên Windows:

```powershell
.\.venv\Scripts\Activate.ps1
```

Cài đặt dependencies:

```powershell
pip install -r requirements.txt
```

Với GPU NVIDIA, cài bản PyTorch có CUDA tương ứng trước khi chạy `pip install -r requirements.txt`, sau đó có thể dùng `--device cuda` và `--4bit` (cần cài thêm `bitsandbytes`).

Tạo file cấu hình từ mẫu:

```powershell
Copy-Item .env.example .env
```

Các biến môi trường chính:

```text
MODEL_DEVICE=cpu            # hoặc cuda, cuda:1
BASE_MODEL=Qwen/Qwen2.5-Coder-3B-Instruct
ADAPTER_PATH=model/e1_qlora_final
SPIDER_DB_PATH=database/spider
SPIDER_EXECUTE_ENABLED=true
```

---

## 7. Chạy CLI

Liệt kê database (không nạp model, không cần `model/`):

```powershell
python cli.py --list
```

Xem schema của một database:

```powershell
python cli.py --schema cinema
```

Mở phiên làm việc tương tác:

```powershell
python cli.py --db cinema
```

Chạy một câu hỏi rồi thoát:

```powershell
python cli.py --db cinema -q "Có bao nhiêu bộ phim?"
```

Ví dụ một phiên làm việc:

```text
$ python cli.py --db cinema
Đang tải model Qwen/Qwen2.5-Coder-3B-Instruct trên cpu (lần đầu có thể mất vài phút)...
Model đã sẵn sàng.
Gõ câu hỏi tiếng Việt, :help để xem lệnh, :quit để thoát.

cinema> Có bao nhiêu bộ phim?
Câu hỏi : Có bao nhiêu bộ phim?
E1 SQL  : SELECT count(*) FROM phim
E3      : không kích hoạt
SQL     : SELECT count(*) FROM "film"
+----------+
| count(*) |
+----------+
| 5        |
+----------+
1 dòng · 842 ms
```

Nếu không truyền `--db`, CLI sẽ yêu cầu chọn database (nhập `db_id`, số thứ tự, hoặc `?` để xem danh sách).

Các lệnh trong phiên làm việc:

| Lệnh | Chức năng |
|---|---|
| `<câu hỏi>` | Sinh SQL và thực thi câu hỏi tiếng Việt |
| `:dbs` | Liệt kê database |
| `:db <db_id>` | Đổi database đang làm việc |
| `:schema [bảng]` | In schema của database hoặc một bảng |
| `:info` | In chi tiết lần truy vấn gần nhất (E2/E3/SQL đã ánh xạ) |
| `:raw <SELECT ...>` | Thực thi trực tiếp một câu SELECT |
| `:help` | Hiện trợ giúp |
| `:quit` | Thoát (Ctrl-C/Ctrl-D cũng thoát) |

Tuỳ chọn dòng lệnh:

| Tuỳ chọn | Ý nghĩa |
|---|---|
| `--db DB_ID` | Chọn database ngay khi khởi động |
| `--list` | Liệt kê database rồi thoát |
| `--schema DB_ID` | In schema rồi thoát |
| `-q`, `--question` | Chạy một câu hỏi rồi thoát (cần `--db`) |
| `--device` | Ghi đè `MODEL_DEVICE` (`cpu`, `cuda`, `cuda:1`) |
| `--4bit` | Nạp 4-bit trên CUDA (cần `bitsandbytes`) |
| `--max-rows N` | Giới hạn số dòng hiển thị (mặc định 100) |
| `--verbose` | In traceback khi có lỗi bất ngờ |

Chạy unit test:

```powershell
python -m unittest discover backend/tests
```

---

## 8. An toàn truy vấn

Ứng dụng terminal chỉ cho phép thực thi truy vấn đọc dữ liệu (`SELECT`).

Các thao tác thay đổi cơ sở dữ liệu như:

```text
INSERT
UPDATE
DELETE
DROP
ALTER
CREATE
```

không được phép thực thi. Ngoài kiểm tra cú pháp, kết nối SQLite được mở ở chế độ `mode=ro`, bật `PRAGMA query_only`, giới hạn thời gian truy vấn và dùng authorizer để chặn hàm/nguồn dữ liệu không an toàn. Kết quả trả về tối đa 100 dòng (`--max-rows` có thể điều chỉnh).

---

## 9. Công nghệ sử dụng

- Python
- PyTorch
- Transformers
- PEFT / QLoRA
- BitsAndBytes
- SQLGlot
- SQLite
- Qwen2.5-Coder-3B-Instruct

---

## 10. Giới hạn hiện tại

Hệ thống hiện vẫn còn một số giới hạn:

- Chưa xử lý đầy đủ bài toán ánh xạ giá trị (value grounding) giữa cách diễn đạt trong câu hỏi và giá trị thực tế trong cơ sở dữ liệu.
- Một số truy vấn `JOIN` phức tạp vẫn có thể đúng cú pháp nhưng chưa chính xác về ngữ nghĩa.
- Kết quả thực nghiệm chính được đánh giá trên tập Dev của ViText2SQL.
- CLI sử dụng Spider SQLite để bảo đảm tính nhất quán với quá trình đánh giá Execution Accuracy.
- Thời gian phản hồi phụ thuộc vào cấu hình máy; chạy trên CPU sẽ chậm hơn đáng kể so với GPU.

---

## 11. Repository

Repository chứa:

- Source code huấn luyện và đánh giá
- NLP pipeline
- E3 constrained decoding
- CLI terminal
- Schema mapper
- Evaluation metrics
- Notebook thực nghiệm

Dataset ViText2SQL, Spider databases và model weights không được phân phối trực tiếp trong repository.

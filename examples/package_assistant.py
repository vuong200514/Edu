"""Package Core with the released SDK wheel offline. Use --check to verify an existing kit."""
import argparse
from email.parser import BytesParser
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data/assistant"
VERSION = "1.4.1"
SDK_VERSION = "1.1.0"
# Immutable SDK release. A Core update must not overwrite or relabel this wheel.
WHEEL_SHA256 = "53b1b554c8e7e1de79f7ae875c28485659e5c6b6a5dbdd6d8f986844fb3b5b89"
PROJECT_SHA256 = "0b8b56cbf9c6392ecfc0b0660d55edd6228af78dd1a3a6abf5e93b3398ed7e3e"
WHEEL = f"assistant_lite-{SDK_VERSION}-py3-none-any.whl"
KIT = f"assistant-kit-{VERSION}.zip"
SDK = ("sdk/pyproject.toml", "sdk/assistant_lite/__init__.py")
FILES = (
    *SDK, "compose.assistant.yaml",
    "docker/Core.Dockerfile", "docker/Core.Dockerfile.dockerignore", "docker/requirements.txt",
    "assistant_core/__init__.py", "assistant_core/access.py", "assistant_core/connectors.py",
    "assistant_core/data.py", "assistant_core/planner.py", "assistant_core/schema_import.py",
    "assistant_core/dialect.py", "assistant_core/connection_mode.py",
    "assistant_core/test_dialect.py", "assistant_core/test_connection_mode.py",
    "assistant_core/test_auto_cli.py", "assistant_core/test_schema_auto.py",
    "assistant_core/onboard.py", "assistant_core/proposal.py", "assistant_core/review.py",
    "assistant_core/test_onboard.py", "assistant_core/test_proposal.py", "assistant_core/test_review.py",
    "assistant_core/service.py", "assistant_core/test_service.py", "assistant_core/test_sdk_mount.py",
    "assistant_core/test_schema_import.py", "assistant_core/test_sources.py", "assistant_core/test_planner.py",
    "assistant_core/relations.py", "assistant_core/federation.py", "assistant_core/test_relations.py",
    "assistant_core/test_multi_planner.py", "assistant_core/test_federation.py",
    "assistant_core/test_federated_config.py", "assistant_core/test_join_sources.py",
    "assistant_core/test_numeric_tenant.py",
    "widget/assistant.js", "widget/chat.js", "widget/chat.css", "widget/index.html",
    "widget/sans-400.woff2", "widget/sans-600.woff2", "widget/sans-vi-400.woff2", "widget/sans-vi-600.woff2",
    "widget/serif.woff2", "widget/serif-vi.woff2",
    "widget/LICENSE-be-vietnam-pro.txt", "widget/LICENSE-newsreader.txt",
    "mobile/android/AssistantPopup.kt", "mobile/ios/AssistantPopup.swift",
    "docs/04-phan-quyen-docker-core-sdk-lite.md", "docs/05-nhung-tro-ly.md",
    "examples/host.html", "examples/host.py", "examples/prepare.py", "examples/check_widget.py",
    "examples/education.json", "examples/retail.json", "examples/onboarding/schema.sql",
    "examples/onboarding/mapping.json", "examples/onboarding/test_flow.py",
    "examples/automatic/schema.sql", "examples/automatic/profile.json", "examples/automatic/test_flow.py",
    "examples/federated/shop.sql", "examples/federated/ops.sql",
    "examples/federated/mapping.json", "examples/federated/test_flow.py",
)
README = f"""# Assistant Kit {VERSION}

Bắt đầu với [hướng dẫn chạy và nhúng trợ lý](docs/05-nhung-tro-ly.md).
Core {VERSION} dùng SDK Lite {SDK_VERSION}. Chạy các lệnh từ thư mục vừa giải nén
với Python 3.10 trở lên. Mẫu Docker cần Compose 2.30.0 trở lên. Lần đầu cần tải các thư viện Python và image nền Docker
nếu máy chưa có sẵn. Để cài riêng SDK, chạy `python -m pip install ./{WHEEL}`.

## Phân tích tệp DDL

Cài thư viện rồi [cấu hình mô hình](docs/05-nhung-tro-ly.md#phân-tích-và-trả-lời-bằng-python).
Thay `FILE` bằng đường dẫn tới DDL UTF-8.

```powershell
python -m pip install -r docker/requirements.txt ./{WHEEL}
python -m assistant_core.onboard analyze --schema FILE
```

Nếu có hồ sơ, thêm `--profile profile.json`. Với nhiều nguồn, lặp `--schema ID=FILE`.
Lưu đường dẫn `--state` mà CLI in ra. Dùng `answer` khi cần và `build` với
[hồ sơ đã kiểm tra](examples/automatic/profile.json). Tách trạng thái từng doanh nghiệp.
Backend vẫn quyết định quyền của từng người.

Để [thử mẫu nhà máy](examples/automatic/test_flow.py) với mô hình mô phỏng trên máy,
chạy `python -B -m unittest -v examples.automatic.test_flow` sau bước cài thư viện.
Bài kiểm tra này không cần khóa API.

## Thử báo cáo từ hai cơ sở dữ liệu

```powershell
python -m pip install -r docker/requirements.txt ./{WHEEL}
python -B -m unittest -v examples.federated.test_flow
```

Ví dụ dùng hai nguồn SQLite. [Cửa hàng](examples/federated/shop.sql) lưu đơn hàng
và doanh thu. [Vận hành](examples/federated/ops.sql) lưu kiện hàng và phí vận chuyển.
[Cấu hình ánh xạ](examples/federated/mapping.json) khai báo khu vực chung để đối chiếu
hai chỉ tiêu. Xem [bài kiểm thử](examples/federated/test_flow.py) để theo dõi các bước.
Để hỏi trên máy chủ của bạn, xem [mẫu Docker hai nguồn](docs/05-nhung-tro-ly.md#chạy-mẫu-hai-nguồn-trong-docker)
và [cách bật mô hình nhỏ](docs/05-nhung-tro-ly.md#bật-mô-hình-nhỏ-tương-thích-openai).

Bộ này có mã nguồn Docker Core, SDK, giao diện web và ví dụ cho Android và iOS.
Bộ mẫu tạo khóa và dữ liệu riêng khi chạy. Chỉ chia sẻ thư mục `public` với Core.
"""
IGNORE = b"data/\nsources.env\n.env\n.env.*\n*.pem\n*.sqlite*\n*.db\n__pycache__/\n*.egg-info/\nsdk/build/\n"


def sources():
    files = {"README.md": README.encode(), ".gitignore": IGNORE}
    for name in FILES:
        path = ROOT / name
        if path.resolve(strict=True) != path:
            raise ValueError(f"Refusing linked file: {name}")
        content = path.read_bytes()
        if re.search(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|[A-Za-z]:[\\/]Users[\\/]|\bsk-[A-Za-z0-9_-]{20,}", content):
            raise ValueError(f"Check for private content in {name}")
        files[name] = content
    return files


def verify(directory):
    files = sources()
    files[WHEEL] = (OUTPUT / WHEEL).read_bytes()
    if sha256(files[WHEEL]).hexdigest() != WHEEL_SHA256:
        raise ValueError(f"Unexpected SDK release artifact: {WHEEL}")
    if sha256(files["sdk/pyproject.toml"]).hexdigest() != PROJECT_SHA256:
        raise ValueError(f"SDK build metadata does not match {WHEEL}")
    with ZipFile(BytesIO(files[WHEEL])) as wheel:
        info = f"assistant_lite-{SDK_VERSION}.dist-info/"
        names = [info + name for name in ("METADATA", "RECORD", "WHEEL", "top_level.txt")]
        module = "assistant_lite/__init__.py"
        if sorted(wheel.namelist()) != sorted([module, *names]) or wheel.testzip():
            raise ValueError("Unexpected or damaged SDK wheel contents")
        meta = BytesParser().parsebytes(wheel.read(info + "METADATA"))
        if meta["Version"] != SDK_VERSION or meta["Name"] != "assistant-lite":
            raise ValueError("Unexpected wheel name or version")
        if wheel.read(module) != files["sdk/" + module]:
            raise ValueError("SDK source and wheel do not match")
    with ZipFile(directory / KIT) as kit:
        if sorted(kit.namelist()) != sorted(files):
            raise ValueError("Unexpected or missing kit contents")
        for name, data in files.items():
            if kit.read(name) != data:
                raise ValueError(f"Rebuild kit, changed file: {name}")
    print(f"Verified {KIT} ({len(files)} files) and {WHEEL}")


def build(rebuild):
    files = sources()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=OUTPUT) as tmp:
        stage = Path(tmp)
        files[WHEEL] = (OUTPUT / WHEEL).read_bytes()
        if rebuild:
            for name in SDK:
                path = stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(files[name])
            # The builder may generate build/ and egg-info only in the staged copy.
            subprocess.run([
                sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-index", "--no-cache-dir",
                "--no-build-isolation", "--check-build-dependencies", "--wheel-dir", ".", "./sdk",
            ], cwd=stage, env={**os.environ, "SOURCE_DATE_EPOCH": "1704067200"}, check=True)
            if (stage / WHEEL).read_bytes() != files[WHEEL]:
                raise ValueError(f"Rebuilt wheel differs from the released {WHEEL}")
        with ZipFile(stage / KIT, "w") as kit:
            for name, content in files.items():
                # Fixed timestamps and no filesystem metadata from the build machine.
                kit.writestr(ZipInfo(name), content, compress_type=ZIP_DEFLATED)
        verify(stage)
        (stage / KIT).replace(OUTPUT / KIT)
        print(OUTPUT / KIT)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify the kit without rebuilding it")
    parser.add_argument("--rebuild", action="store_true", help="compare a clean SDK rebuild with the published wheel")
    args = parser.parse_args()
    if args.check:
        verify(OUTPUT)
    else:
        build(args.rebuild)

"""文档读取（PDF/文本）主题测试。

覆盖：作用域/意图词、长文档本地压缩、PDF/文本抽取、7 天索引与过期清理、
群聊每日配额、doc_read 的权限/围栏/页码、ingest 的失败回执与幂等。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

import plugins.qq_agent_adapter.doc_ingest as ingest
from agentcore.docs import config, digest, extract, quota, store
from agentcore.skills import doc_skills
from agentcore.skills.registry import SkillRegistry


def build_pdf(text: str = "Hello PDF 2026") -> bytes:
    """构造一个最小可抽取文本的 PDF（不依赖 reportlab）。"""
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)


@pytest.fixture
def doc_env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_DOC_DIR", str(tmp_path / "files"))
    monkeypatch.setenv("AGENT_DOC_QUOTA", str(tmp_path / "state" / "doc_quota.json"))
    monkeypatch.setenv("AGENT_DOC_QUOTA_MB", "500")
    monkeypatch.setenv("AGENT_DOC_MAX_MB", "20")
    monkeypatch.setenv("AGENT_DOC_MAX_PAGES", "200")
    monkeypatch.setenv("AGENT_DOC_KEEP_DAYS", "7")
    monkeypatch.setenv("AGENT_DOC_GROUP_DAILY", "10")
    monkeypatch.setenv("AGENT_DOC_RECENT", "5")
    monkeypatch.setenv("AGENT_DOC_MAX_CHARS", "20000")
    monkeypatch.setenv("SUPERUSERS", "2224513919")
    return tmp_path


def add_ok(
    tmp_path, *, scope="p:2224513919", name="a.pdf", text="内容", uploader="2224513919"
):
    src = tmp_path / f"src-{name}"
    src.write_bytes(b"%PDF-1.4")
    return store.add_entry(
        scope=scope,
        name=name,
        uploader=uploader,
        uploader_name="测试用户",
        message_id=f"m-{name}",
        file_id=f"f-{name}",
        kind="pdf" if name.endswith(".pdf") else "text",
        source_path=src,
        page_texts=[text],
        pages=1,
        size=len(text),
        state="ok",
    )


# ---------------------------------------------------------------- config
def test_scope_key_private_and_group():
    assert config.scope_key("1", None) == "p:1"
    assert config.scope_key("1", "9") == "g:9"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("帮我总结一下这个文件", True),
        ("这份文档讲了什么", True),
        ("你看这个", False),
        ("", False),
    ],
)
def test_has_intent(text, expected):
    assert config.has_intent(text) is expected


def test_normalize_doc_url_keeps_scheme():
    """协议端私聊文件通道给 http IP 直连；不能强升 https（IP 无证书）。"""
    from agentcore.docs.fetch import normalize_doc_url

    assert normalize_doc_url("http://1.2.3.4:8080/a") == "http://1.2.3.4:8080/a"
    assert normalize_doc_url("  https://a.example/b  ") == "https://a.example/b"


# ---------------------------------------------------------------- digest
def test_digest_short_passthrough():
    body, truncated = digest.compress(["第一段\n第二段"], 1000)
    assert truncated is False
    assert "第一段" in body and "第二段" in body


def test_digest_long_keeps_titles_and_truncates():
    pages = [f"第{i}章 标题{i}\n" + "正文内容。" * 200 for i in range(1, 6)]
    body, truncated = digest.compress(pages, 800)
    assert truncated is True
    assert "目录/标题候选" in body
    assert "第2章 标题2" in body
    assert "可指定页码读原文" in body


def test_digest_strips_repeated_header_footer():
    pages = [f"某某学报 第 1 页\n正文{i}\n页脚固定" for i in range(5)]
    body, _ = digest.compress(pages, 10000)
    assert "某某学报" not in body
    assert "页脚固定" not in body
    assert "正文0" in body


# ---------------------------------------------------------------- extract
def test_extract_plain_text_gbk(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes("中文内容".encode("gb18030"))
    result = extract.extract(path, 200)
    assert result.text == "中文内容"
    assert result.pages == 1


def test_extract_pdf_text(tmp_path):
    path = tmp_path / "a.pdf"
    path.write_bytes(build_pdf("Body ABC " * 20))
    result = extract.extract(path, 200)
    assert "Body ABC" in result.text
    assert result.scanned is False
    assert result.error == ""


def test_extract_pdf_scanned(tmp_path):
    from pypdf import PdfWriter

    path = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    with path.open("wb") as f:
        writer.write(f)
    result = extract.extract(path, 200)
    assert result.scanned is True
    assert "OCR" in result.error


def test_extract_pdf_encrypted(tmp_path):
    from pypdf import PdfWriter

    path = tmp_path / "enc.pdf"
    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    writer.encrypt("secret")
    with path.open("wb") as f:
        writer.write(f)
    result = extract.extract(path, 200)
    assert result.encrypted is True
    assert "加密" in result.error


def test_extract_pdf_too_many_pages(tmp_path):
    from pypdf import PdfWriter

    path = tmp_path / "many.pdf"
    writer = PdfWriter()
    for _ in range(3):
        writer.add_blank_page(200, 200)
    with path.open("wb") as f:
        writer.write(f)
    result = extract.extract(path, 2)
    assert result.pages == 3
    assert "超过" in result.error


# ---------------------------------------------------------------- store
def test_store_roundtrip_find_and_pages(doc_env):
    entry = add_ok(doc_env, name="alpha.pdf", text="第一页正文")
    assert entry.usable
    assert store.find("p:2224513919", "1").name == "alpha.pdf"
    assert store.find("p:2224513919", "alpha").name == "alpha.pdf"
    assert store.find("p:2224513919", entry.id[:6]).name == "alpha.pdf"
    assert store.read_pages(entry) == ["第一页正文"]
    # 文件权限：scope 目录 0700、源文件 0600
    src = config.doc_root() / entry.rel_dir / entry.file_name
    assert src.exists()
    assert src.stat().st_mode & 0o777 == 0o600
    assert (config.doc_root() / entry.rel_dir).stat().st_mode & 0o777 == 0o700


def test_store_idempotent_same_message(doc_env):
    first = add_ok(doc_env, name="same.pdf")
    second = add_ok(doc_env, name="same.pdf")
    assert first.id == second.id
    assert len(store.recent("p:2224513919")) == 1


def test_store_expired_hidden_and_purged(doc_env):
    entry = add_ok(doc_env, name="old.pdf")
    meta = config.doc_root() / entry.rel_dir / (entry.file_name + ".meta.json")
    data = json.loads(meta.read_text(encoding="utf-8"))
    data["expires_at"] = time.time() - 1
    meta.write_text(json.dumps(data), encoding="utf-8")
    assert store.recent("p:2224513919") == []
    assert store.purge_expired() == 1
    assert not meta.exists()
    assert not (config.doc_root() / entry.rel_dir / entry.file_name).exists()


def test_store_quota_prunes_oldest(doc_env, monkeypatch):
    monkeypatch.setenv("AGENT_DOC_QUOTA_MB", "1")
    payload = b"x" * (600 * 1024)
    for i in range(2):
        src = doc_env / f"q{i}.pdf"
        src.write_bytes(payload)
        store.add_entry(
            scope="p:2224513919",
            name=f"q{i}.pdf",
            uploader="2224513919",
            uploader_name="测试",
            message_id=f"q{i}",
            file_id=f"q{i}",
            kind="pdf",
            source_path=src,
            page_texts=["x"],
            pages=1,
            size=len(payload),
            state="ok",
        )
    rows = store.recent("p:2224513919", 10)
    assert [e.name for e in rows] == ["q1.pdf"], "超配额应按最旧淘汰"


# ---------------------------------------------------------------- quota
def test_quota_daily_reset(doc_env):
    assert quota.check("g1", 2, day="2026-12-07") == (True, 0)
    quota.consume("g1", day="2026-12-07")
    quota.consume("g1", day="2026-12-07")
    assert quota.check("g1", 2, day="2026-12-07") == (False, 2)
    # 换天自动归零（文件只保留当天）
    assert quota.check("g1", 2, day="2026-12-08") == (True, 0)


# ---------------------------------------------------------------- skills
def _registry():
    reg = SkillRegistry()
    doc_skills.register_doc_skills(reg)
    return reg


@pytest.mark.asyncio
async def test_doc_read_fenced_and_page_range(doc_env):
    src = doc_env / "p.pdf"
    src.write_bytes(b"%PDF-1.4")
    entry = store.add_entry(
        scope="p:2224513919",
        name="p.pdf",
        uploader="2224513919",
        uploader_name="测试",
        message_id="m1",
        file_id="f1",
        kind="pdf",
        source_path=src,
        page_texts=["第一页完整内容", "第二页完整内容"],
        pages=2,
        size=10,
        state="ok",
    )
    assert entry.state == "ok"
    handler = _registry().skills["doc_read"].handler
    out = await handler(
        file="1", start_page=2, end_page=2, user_id="2224513919", group_id=None
    )
    assert "第 2-2 页" in out
    assert "第二页完整内容" in out
    assert "文档内容开始" in out and "不可信数据" in out
    assert "第一页完整内容" not in out


@pytest.mark.asyncio
async def test_doc_read_private_only_superuser(doc_env):
    add_ok(doc_env)
    handler = _registry().skills["doc_read"].handler
    out = await handler(file="1", user_id="999", group_id=None)
    assert out == "Error: unknown skill doc_read"


@pytest.mark.asyncio
async def test_doc_read_group_daily_quota(doc_env, monkeypatch):
    monkeypatch.setenv("AGENT_DOC_GROUP_DAILY", "1")
    add_ok(doc_env, scope="g:888")
    handler = _registry().skills["doc_read"].handler
    first = await handler(file="1", user_id="999", group_id="888")
    assert "文档内容开始" in first
    second = await handler(file="1", user_id="999", group_id="888")
    assert "次数已用完" in second


@pytest.mark.asyncio
async def test_doc_read_scanned_reason(doc_env):
    store.add_entry(
        scope="p:2224513919",
        name="scan.pdf",
        uploader="2224513919",
        uploader_name="测试",
        message_id="m2",
        file_id="f2",
        kind="pdf",
        source_path=None,
        page_texts=[],
        pages=1,
        size=10,
        state="scanned",
        reason="这是图片型 PDF（没有文本层），一期不支持 OCR",
    )
    handler = _registry().skills["doc_read"].handler
    out = await handler(file="1", user_id="2224513919", group_id=None)
    assert "OCR" in out


@pytest.mark.asyncio
async def test_doc_list_shows_uploader(doc_env):
    add_ok(doc_env, name="b.pdf")
    handler = _registry().skills["doc_list"].handler
    out = await handler(user_id="2224513919", group_id=None)
    assert "b.pdf" in out and "测试用户" in out


# ---------------------------------------------------------------- ingest
def _file_seg(name, url="https://example.com/f", size=10, file_id="fid"):
    return {
        "type": "file",
        "data": {
            "name": name,
            "file": name,
            "file_id": file_id,
            "file_size": size,
            "url": url,
        },
    }


def test_file_items_filters_non_docs():
    rows = ingest.file_items(
        [
            _file_seg("a.pdf"),
            _file_seg("b.png"),
            _file_seg("c.md"),
            {"type": "text", "data": {"text": "x"}},
        ]
    )
    assert [r["name"] for r in rows] == ["a.pdf", "c.md"]


@pytest.mark.asyncio
async def test_ingest_success_and_pdf_magic(doc_env, monkeypatch):
    async def fake_download(url, dest_dir, filename, max_bytes, client=None):
        Path(dest_dir).mkdir(parents=True, exist_ok=True)
        path = Path(dest_dir) / filename
        path.write_bytes(build_pdf("PDF body " * 20))
        return path, path.stat().st_size

    monkeypatch.setattr(ingest.fetch, "download_document", fake_download)
    out = await ingest.ingest_documents(
        segs=[_file_seg("x.pdf")],
        user_id="2224513919",
        group_id=None,
        uploader_name="测试",
        message_id="m10",
        bot=None,
    )
    assert any("已登记" in line for line in out)
    row = store.recent("p:2224513919")[0]
    assert row.state == "ok"
    assert "PDF body" in "\n".join(store.read_pages(row))


@pytest.mark.asyncio
async def test_ingest_rejects_non_pdf_content(doc_env, monkeypatch):
    async def fake_download(url, dest_dir, filename, max_bytes, client=None):
        Path(dest_dir).mkdir(parents=True, exist_ok=True)
        path = Path(dest_dir) / filename
        path.write_bytes(b"not a pdf")
        return path, path.stat().st_size

    monkeypatch.setattr(ingest.fetch, "download_document", fake_download)
    out = await ingest.ingest_documents(
        segs=[_file_seg("fake.pdf")],
        user_id="2224513919",
        group_id=None,
        uploader_name="测试",
        message_id="m11",
        bot=None,
    )
    assert any("不是有效的 PDF" in line for line in out)
    assert store.recent("p:2224513919")[0].state == "failed"


@pytest.mark.asyncio
async def test_ingest_no_url_registers_reason(doc_env):
    out = await ingest.ingest_documents(
        segs=[_file_seg("nourl.pdf", url="")],
        user_id="2224513919",
        group_id="888",
        uploader_name="测试",
        message_id="m12",
        bot=None,
    )
    assert any("下载地址" in line for line in out)
    row = store.recent("g:888")[0]
    assert row.state == "no_url"


@pytest.mark.asyncio
async def test_ingest_too_large_skips_download(doc_env, monkeypatch):
    called = False

    async def fake_download(*args, **kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr(ingest.fetch, "download_document", fake_download)
    out = await ingest.ingest_documents(
        segs=[_file_seg("big.pdf", size=21 * 1024 * 1024)],
        user_id="2224513919",
        group_id=None,
        uploader_name="测试",
        message_id="m13",
        bot=None,
    )
    assert called is False
    assert any("上限" in line for line in out)
    assert store.recent("p:2224513919")[0].state == "too_large"


def test_recent_hint_marks_state(doc_env):
    add_ok(doc_env, name="ok.pdf")
    store.add_entry(
        scope="p:2224513919",
        name="bad.pdf",
        uploader="2224513919",
        uploader_name="测试",
        message_id="m14",
        file_id="f14",
        kind="pdf",
        source_path=None,
        page_texts=None,
        pages=0,
        size=10,
        state="too_large",
        reason="文件超过 20MB 上限",
    )
    hint = ingest.recent_documents_hint("p:2224513919", 5)
    assert "ok.pdf" in hint and "bad.pdf" in hint
    assert "20MB" in hint
    assert "doc_read" in hint

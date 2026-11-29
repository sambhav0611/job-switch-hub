from worker.jobhub import resume


def make_pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, x)


def test_drive_and_docs_links_become_direct_downloads():
    assert resume.normalize_url("https://drive.google.com/file/d/ABC_123-x/view?usp=sharing") == \
        "https://drive.google.com/uc?export=download&id=ABC_123-x"
    assert resume.normalize_url("https://drive.google.com/open?id=ZZ9") == "https://drive.google.com/uc?export=download&id=ZZ9"
    assert resume.normalize_url("https://docs.google.com/document/d/DOC1/edit") == \
        "https://docs.google.com/document/d/DOC1/export?format=txt"
    assert resume.normalize_url("https://me.com/cv.pdf") == "https://me.com/cv.pdf"


def test_pdf_text_extraction():
    assert "Senior Java Engineer" in resume.to_text(make_pdf("Senior Java Engineer"), "application/pdf")


def test_html_and_plain_text():
    assert resume.to_text(b"<html><body><h1>Jane</h1><p>Java dev</p></body></html>", "text/html") == "Jane\nJava dev"
    assert resume.to_text(b"plain  text", "text/plain") == "plain text"


def test_too_short_resume_is_rejected():
    class R:
        content, headers = b"login required", {"content-type": "text/html"}
        def raise_for_status(self): pass
    class S:
        def get(self, *a, **k): return R()
    try:
        resume.load("https://x/y", S())
        raise AssertionError("expected ValueError")
    except ValueError as e:
        assert "readable characters" in str(e)

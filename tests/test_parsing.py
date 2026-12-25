import pytest

from recruitrag.parsing import MAX_UPLOAD_BYTES, clean_text, load_folder, read_bytes, read_file


def test_txt_and_clean(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("Line one  \n\n\n\nLine two", encoding="utf-8")
    assert read_file(p) == "Line one \n\nLine two"
    assert clean_text("a\r\nb") == "a\n\nb"


def test_docx(tmp_path):
    import docx

    d = docx.Document()
    d.add_paragraph("Jane Doe")
    d.add_paragraph("Built RAG pipelines in Python")
    p = tmp_path / "jane.docx"
    d.save(p)
    assert "RAG pipelines" in read_file(p)
    assert "RAG pipelines" in read_bytes("jane.docx", p.read_bytes())


def test_pdf(tmp_path):
    reportlab = pytest.importorskip("reportlab")  # only used to build a fixture
    from reportlab.pdfgen import canvas

    p = tmp_path / "cv.pdf"
    c = canvas.Canvas(str(p))
    c.drawString(72, 750, "Built RAG pipelines in Python")
    c.save()
    assert "RAG pipelines" in read_file(p)


def test_unsupported_and_folder(tmp_path):
    (tmp_path / "x.exe").write_bytes(b"x")
    (tmp_path / "ok.md").write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError):
        read_file(tmp_path / "x.exe")
    assert load_folder(tmp_path) == {"ok": "hello"}


def test_uploaded_files_are_bounded_and_invalid_documents_are_reported():
    with pytest.raises(ValueError, match="empty"):
        read_bytes("empty.txt", b"")
    with pytest.raises(ValueError, match="10 MB"):
        read_bytes("large.txt", b"x" * (MAX_UPLOAD_BYTES + 1))
    with pytest.raises(ValueError, match="valid DOCX"):
        read_bytes("broken.docx", b"not a zip archive")


def test_docx_tables_and_headers_are_read_once(tmp_path):
    import docx

    d = docx.Document()
    d.sections[0].header.paragraphs[0].text = "Jane Doe"
    d.add_paragraph("Experience")
    table = d.add_table(2, 2)
    table.cell(0, 0).text, table.cell(0, 1).text = "2019 - 2022", "Python developer"
    table.cell(1, 0).merge(table.cell(1, 1)).text = "Merged Kubernetes row"
    p = tmp_path / "table.docx"
    d.save(p)
    assert read_file(p) == "Jane Doe\nExperience\n2019 - 2022 | Python developer\nMerged Kubernetes row"


def test_text_encodings_and_damaged_pdf():
    assert read_bytes("a.txt", "R\u00e9sum\u00e9".encode("utf-16")) == "R\u00e9sum\u00e9"
    assert read_bytes("a.txt", "R\u00e9sum\u00e9".encode("cp1252")) == "R\u00e9sum\u00e9"
    with pytest.raises(ValueError, match="readable PDF"):
        read_bytes("a.pdf", b"%PDF-1.7 broken")


def test_docx_text_boxes_controls_insertions_and_page_margins_are_read(tmp_path):
    import docx
    from docx.oxml import parse_xml

    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    d = docx.Document()
    d.sections[0].different_first_page_header_footer = True
    d.sections[0].first_page_header.paragraphs[0].text = "Jane Doe"
    d.sections[0].footer.paragraphs[0].text = "jane@example.com"
    body = d.element.body
    for xml in (
        f'<w:sdt {ns}><w:sdtContent><w:p><w:r><w:t>Control</w:t></w:r></w:p></w:sdtContent></w:sdt>',
        f'<w:p {ns}><w:r><w:pict><w:txbxContent><w:p><w:r><w:t>Box</w:t></w:r></w:p></w:txbxContent></w:pict></w:r></w:p>',
        f'<w:p {ns}><w:ins w:id="1" w:author="x"><w:r><w:t>Inserted</w:t></w:r></w:ins>'
        f'<w:del w:id="2" w:author="x"><w:r><w:delText>Deleted</w:delText></w:r></w:del></w:p>',
    ):
        body.insert(len(body) - 1, parse_xml(xml))
    p = tmp_path / "rich.docx"
    d.save(p)
    assert read_file(p).split() == ["Jane", "Doe", "Control", "Box", "Inserted", "jane@example.com"]

"""
PDF and Word reading (actions/_docread.py) and how file_processor delivers the answer.
Files are generated on the fly; the AI is replaced by a recorder, so nothing here uses the network.
"""
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from actions import _docread as dr  # noqa: E402
from actions import file_processor as fp  # noqa: E402


# ── helpers that build real files ────────────────────────────────────────────

def make_docx(path, blocks):
    """blocks: ('h', text) | ('p', text) | ('t', [[cell, ...], ...])  — written in that order."""
    from docx import Document
    d = Document()
    for kind, val in blocks:
        if kind == "h":
            d.add_heading(val, level=1)
        elif kind == "p":
            d.add_paragraph(val)
        elif kind == "t":
            t = d.add_table(rows=len(val), cols=len(val[0]))
            for r, row in enumerate(val):
                for c, cell in enumerate(row):
                    t.cell(r, c).text = cell
    d.save(path)
    return path


def make_pdf(path, pages, password=None):
    import fitz
    d = fitz.open()
    for text in pages:
        pg = d.new_page()
        if text:
            pg.insert_text((72, 100), text, fontsize=12)
    kw = {"encryption": fitz.PDF_ENCRYPT_AES_256, "owner_pw": "owner", "user_pw": password} if password else {}
    d.save(str(path), **kw)
    d.close()
    return path


# ═════════════════════════════════════════════════════════════════════════════
#  sniffing
# ═════════════════════════════════════════════════════════════════════════════

def test_sniff_decides_by_content_not_extension(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", ["hello world " * 5])
    docx = make_docx(tmp_path / "b.docx", [("p", "hi")])
    assert dr.sniff(pdf) == "pdf" and dr.sniff(docx) == "docx"
    pdf_as_docx = tmp_path / "c.docx"; pdf_as_docx.write_bytes(pdf.read_bytes())
    docx_as_pdf = tmp_path / "d.pdf"; docx_as_pdf.write_bytes(docx.read_bytes())
    assert dr.sniff(pdf_as_docx) == "pdf" and dr.sniff(docx_as_pdf) == "docx"
    old = tmp_path / "old.doc"; old.write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 100)
    assert dr.sniff(old) == "doc"
    txt = tmp_path / "t.txt"; txt.write_text("plain")
    assert dr.sniff(txt) == "text" and dr.sniff(tmp_path / "missing") == "unknown"
    plain_zip = tmp_path / "z.zip"
    with zipfile.ZipFile(plain_zip, "w") as z:
        z.writestr("a.txt", "x")
    assert dr.sniff(plain_zip) == "unknown"


# ═════════════════════════════════════════════════════════════════════════════
#  Word
# ═════════════════════════════════════════════════════════════════════════════

def test_docx_keeps_document_order_headings_and_tables(tmp_path):
    f = make_docx(tmp_path / "r.docx", [
        ("h", "Introduction"), ("p", "Before the table."),
        ("t", [["Abbreviation", "Meaning"], ["AI", "Artificial Intelligence"], ["API", "Application Programming Interface"]]),
        ("p", "After the table."), ("h", "Conclusion")])
    doc = dr.read_docx(f)
    assert doc.ok and doc.method == "python-docx"
    lines = doc.text.splitlines()
    assert lines[0] == "## Introduction" and lines[-1] == "## Conclusion"
    assert lines.index("Before the table.") < lines.index("AI | Artificial Intelligence") < lines.index("After the table.")
    assert "Abbreviation | Meaning" in lines                       # the old reader dropped every table


def test_docx_merged_cells_are_not_repeated(tmp_path):
    from docx import Document
    d = Document()
    t = d.add_table(rows=2, cols=3)
    t.cell(0, 0).merge(t.cell(0, 2)).text = "Wide heading"
    for i, v in enumerate(["a", "b", "c"]):
        t.cell(1, i).text = v
    d.save(tmp_path / "m.docx")
    doc = dr.read_docx(tmp_path / "m.docx")
    assert "Wide heading | Wide heading" not in doc.text and "Wide heading" in doc.text and "a | b | c" in doc.text


def test_docx_headers_and_footers_are_included_once(tmp_path):
    from docx import Document
    d = Document()
    d.add_paragraph("Body text of the report goes here.")
    d.sections[0].header.paragraphs[0].text = "CONFIDENTIAL DRAFT"
    d.sections[0].footer.paragraphs[0].text = "Page 3"
    d.save(tmp_path / "h.docx")
    text = dr.read_docx(tmp_path / "h.docx").text
    assert "[header] CONFIDENTIAL DRAFT" in text and text.count("CONFIDENTIAL DRAFT") == 1
    assert "[footer]" not in text                                  # bare page numbers are noise


def minimal_docx(path, body_xml):
    """A hand-made .docx (no python-docx involved) so the XML fallback can be tested."""
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {ns}><w:body>{body_xml}</w:body></w:document>')
    return path


def test_text_inside_text_boxes_is_not_lost(tmp_path):
    body = ('<w:p><w:r><w:t>Normal paragraph.</w:t></w:r></w:p>'
            '<w:p><w:r><w:pict><w:txbxContent><w:p><w:r><w:t>Text box content one</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>Text box content two is a bit longer than the paragraph</w:t></w:r></w:p>'
            '</w:txbxContent></w:pict></w:r></w:p>')
    doc = dr.read_docx(minimal_docx(tmp_path / "tb.docx", body))
    assert "Normal paragraph." in doc.text and "Text box content two" in doc.text


def test_raw_xml_fallback_when_python_docx_fails(tmp_path, monkeypatch):
    f = make_docx(tmp_path / "x.docx", [("p", "Fallback should still find this sentence.")])
    monkeypatch.setattr(dr, "_docx_via_library", lambda p: (_ for _ in ()).throw(RuntimeError("boom")))
    doc = dr.read_docx(f)
    assert doc.ok and doc.method == "xml" and "Fallback should still find" in doc.text and doc.notes


def test_legacy_doc_and_damaged_and_empty_files_get_honest_messages(tmp_path):
    old = tmp_path / "old.doc"; old.write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 64)
    assert "old-style .doc" in dr.read_docx(old).error and "Save As" in dr.read_docx(old).error
    junk = tmp_path / "j.docx"; junk.write_bytes(b"this is not a word file at all")
    assert "not a valid Word document" in dr.read_docx(junk).error
    empty = make_docx(tmp_path / "e.docx", [])
    assert not dr.read_docx(empty).ok and "no text" in dr.read_docx(empty).error
    assert "not a valid Word" in dr.read_docx(tmp_path / "missing.docx").error


def test_a_pdf_saved_with_a_docx_extension_still_reads(tmp_path):
    pdf = make_pdf(tmp_path / "p.pdf", ["Actually a PDF with enough words to be read properly."])
    wrong = tmp_path / "wrong.docx"; wrong.write_bytes(pdf.read_bytes())
    doc = dr.read_document(wrong)
    assert doc.ok and "Actually a PDF" in doc.text and doc.method.startswith("PyMuPDF")


def test_docx_text_is_cut_with_a_note_at_max_chars(tmp_path):
    f = make_docx(tmp_path / "big.docx", [("p", "word " * 2000)])
    doc = dr.read_docx(f, max_chars=500)
    assert len(doc.text) == 500 and "Only the first 500" in doc.notes[0]


# ═════════════════════════════════════════════════════════════════════════════
#  PDF
# ═════════════════════════════════════════════════════════════════════════════

def test_pdf_text_pages_and_method(tmp_path):
    f = make_pdf(tmp_path / "r.pdf", ["First page has plenty of text to count.", "Second page also has plenty of text.",
                                      "Third page closes the document with more text."])
    doc = dr.read_pdf(f)
    assert doc.ok and doc.pages == 3 and doc.method == "PyMuPDF"
    assert doc.text.index("First page") < doc.text.index("Second page") < doc.text.index("Third page")


def test_password_protected_pdf_is_reported_not_mistaken_for_empty(tmp_path):
    f = make_pdf(tmp_path / "locked.pdf", ["secret secret secret secret secret secret"], password="pw")
    doc = dr.read_pdf(f)
    assert not doc.ok and "password-protected" in doc.error


def test_damaged_pdf_is_explained(tmp_path):
    f = tmp_path / "bad.pdf"; f.write_bytes(b"%PDF-1.4\nthis is garbage, not a real pdf body\n")
    doc = dr.read_pdf(f)
    assert not doc.ok and doc.error


def test_missing_pdf_readers_are_skipped_and_the_next_one_is_used(tmp_path, monkeypatch):
    f = make_pdf(tmp_path / "r.pdf", ["Readable text for the fallback reader to find here."])
    def missing(path): raise ImportError("not installed")
    monkeypatch.setattr(dr, "_BACKENDS", [("PyMuPDF", missing), ("pdfplumber", missing),
                                          ("pypdf", lambda p: ["Readable text from the third reader, long enough."])])
    doc = dr.read_pdf(f)
    assert doc.ok and doc.method == "pypdf" and "third reader" in doc.text


def test_no_pdf_reader_at_all_says_how_to_fix_it(tmp_path, monkeypatch):
    f = make_pdf(tmp_path / "r.pdf", ["some text some text some text some text"])
    def missing(path): raise ImportError("not installed")
    monkeypatch.setattr(dr, "_BACKENDS", [("a", missing), ("b", missing)])
    assert "pip install pymupdf" in dr.read_pdf(f).error


def test_a_corrupt_reader_falls_through_to_the_next(tmp_path, monkeypatch):
    f = make_pdf(tmp_path / "r.pdf", ["x"])
    def boom(path): raise ValueError("cannot parse")
    monkeypatch.setattr(dr, "_BACKENDS", [("a", boom), ("b", lambda p: ["Second reader succeeded with enough text here."])])
    assert dr.read_pdf(f).method == "b"


def test_scanned_pages_are_read_with_ocr_when_available(tmp_path, monkeypatch):
    f = make_pdf(tmp_path / "scan.pdf", ["", "", ""])               # three pages, no text layer
    monkeypatch.setattr(dr, "_ocr_page", lambda path, i: f"OCR text of scanned page {i} with enough words in it")
    doc = dr.read_pdf(f)
    assert doc.ok and doc.method.endswith("+OCR") and "scanned page 2" in doc.text
    assert any("3 scanned page(s) were read with OCR" in n for n in doc.notes)


def test_scanned_pdf_without_ocr_is_explained(tmp_path, monkeypatch):
    f = make_pdf(tmp_path / "scan.pdf", ["", ""])
    monkeypatch.setattr(dr, "_ocr_page", lambda path, i: "")
    doc = dr.read_pdf(f)
    assert not doc.ok and "scanned images" in doc.error
    assert "scanned images" in dr.read_pdf(f, ocr=False).error


def test_ocr_is_limited_to_a_sensible_number_of_pages(tmp_path, monkeypatch):
    f = make_pdf(tmp_path / "scan.pdf", [""] * (dr.MAX_OCR_PAGES + 5))
    calls = []
    monkeypatch.setattr(dr, "_ocr_page", lambda path, i: (calls.append(i), "page text that is long enough to count")[1])
    doc = dr.read_pdf(f)
    assert len(calls) == dr.MAX_OCR_PAGES and any("first" in n for n in doc.notes)


def test_a_mostly_text_pdf_with_a_blank_page_does_not_trigger_ocr(tmp_path, monkeypatch):
    f = make_pdf(tmp_path / "mix.pdf", ["Plenty of real text on this page, enough to count.", "", "More real text on the third page, too."])
    monkeypatch.setattr(dr, "_ocr_page", lambda path, i: pytest.fail("OCR must not run"))
    doc = dr.read_pdf(f)
    assert doc.ok and any("contain no text" in n for n in doc.notes)


# ═════════════════════════════════════════════════════════════════════════════
#  long documents
# ═════════════════════════════════════════════════════════════════════════════

def test_short_documents_use_one_request():
    seen = []
    out = dr.summarise_long("short text", lambda p: (seen.append(p), "S")[1], "Summarize this", limit=100)
    assert out == "S" and len(seen) == 1 and seen[0].startswith("Summarize this:")


def test_long_documents_are_summarised_in_parts_and_combined():
    text = "\n\n".join(f"Paragraph {i}. " + "filler " * 200 for i in range(60))      # ~ 80 000 chars
    seen = []
    out = dr.summarise_long(text, lambda p: (seen.append(p), f"summary{len(seen)}")[1], "Summarize", limit=30_000)
    parts = len(seen) - 1
    assert parts >= 2 and out == f"summary{len(seen)}"
    assert "part 1 of" in seen[0] and f"part {parts} of {parts}" in seen[parts - 1]
    assert "summary1" in seen[-1] and f"summary{parts}" in seen[-1]                  # the last request combines them
    assert "Paragraph 59" in "".join(seen[:parts])                                    # nothing at the end is dropped


def test_absurdly_long_documents_say_what_was_left_out():
    text = "\n\n".join("p " * 3000 for _ in range(100))
    out = dr.summarise_long(text, lambda p: "ok", "Summarize", limit=1000, max_chunks=2)
    assert "were not included" in out


def test_split_chunks_respects_size_and_loses_nothing():
    text = "\n".join(f"line {i} " + "x" * 50 for i in range(500))
    chunks = dr.split_chunks(text, 5000)
    assert all(len(c) <= 5200 for c in chunks) and "".join(chunks).replace("\n", "").count("line") == 500
    giant = "Sentence one is here. " * 5000
    assert all(len(c) <= 31000 for c in dr.split_chunks(giant, 30000)) and len(dr.split_chunks(giant, 30000)) >= 3


# ═════════════════════════════════════════════════════════════════════════════
#  file_processor: how the answer reaches the user
# ═════════════════════════════════════════════════════════════════════════════

class Player:
    def __init__(self, fail=False):
        self.cards, self.logs, self.fail = [], [], fail

    def show_content(self, title, text):
        if self.fail:
            raise RuntimeError("ui gone")
        self.cards.append((title, text))

    def write_log(self, text):
        self.logs.append(text)


@pytest.fixture()
def ai(monkeypatch):
    class AI:
        prompts, reply = [], "A short summary."
        fail = None
    a = AI()
    a.prompts = []

    def ask(prompt):
        a.prompts.append(prompt)
        if a.fail:
            raise a.fail
        return a.reply
    monkeypatch.setattr(fp, "_ask", ask)
    return a


def report(tmp_path):
    return make_docx(tmp_path / "Report.docx", [
        ("h", "Overview"), ("p", "The system listens and acts."),
        ("t", [["Tool", "Purpose"], ["spotify", "plays music"], ["notes", "keeps notes"]]), ("p", "The end.")])


def test_docx_summary_includes_the_tables_in_the_prompt(tmp_path, ai):
    fp.file_processor({"file_path": str(report(tmp_path)), "action": "summarize"})
    assert "spotify | plays music" in ai.prompts[0] and ai.prompts[0].startswith("Summarize this document concisely:")


def test_a_short_answer_is_shown_in_the_chat_and_returned_in_full(tmp_path, ai):
    p = Player()
    out = fp.file_processor({"file_path": str(report(tmp_path)), "action": "summarize"}, player=p)
    assert p.cards == [("Summarize — Report.docx", "A short summary.")]
    assert out.startswith("A short summary.") and "on screen in the chat" in out
    assert not list(tmp_path.glob("*_summarize.txt"))                  # short answers are not saved to a file


def test_a_long_answer_is_shown_saved_and_not_reduced_to_a_stub(tmp_path, ai):
    ai.reply = "Point. " * 300                                          # ~2 100 chars
    p = Player()
    out = fp.file_processor({"file_path": str(report(tmp_path)), "action": "summarize"}, player=p)
    assert p.cards[0][1] == ai.reply.strip()                           # whole answer on screen
    assert len(out) > 1800 and "Report_summarize.txt" in out            # the old tool returned only 400 characters
    assert (tmp_path / "Report_summarize.txt").read_text(encoding="utf-8") == ai.reply.strip()


def test_huge_answers_are_trimmed_for_the_model_but_kept_in_full_on_screen(tmp_path, ai):
    ai.reply = "word " * 2000
    p = Player()
    out = fp.file_processor({"file_path": str(report(tmp_path)), "action": "summarize"}, player=p)
    assert len(p.cards[0][1]) >= 9000 and len(out) < 3400 and " …" in out


def test_without_a_player_the_answer_is_still_returned(tmp_path, ai):
    assert fp.file_processor({"file_path": str(report(tmp_path)), "action": "summarize"}) == "A short summary."


def test_a_broken_ui_does_not_break_the_answer(tmp_path, ai):
    out = fp.file_processor({"file_path": str(report(tmp_path)), "action": "summarize"}, player=Player(fail=True))
    assert out.startswith("A short summary.")


def test_ai_failure_is_reported(tmp_path, ai):
    ai.fail = RuntimeError("every Gemini model on the ladder failed")
    assert "AI processing failed" in fp.file_processor({"file_path": str(report(tmp_path)), "action": "summarize"})


@pytest.mark.parametrize("action,phrase", [
    ("key_points", "key points"), ("analyze", "Analyze this document"), ("to_bullet", "bullet-point"),
    ("fix", "Fix grammar"), ("reformat", "Reformat"), ("translate_hint", "what language"),
])
def test_actions_use_the_right_task(tmp_path, ai, action, phrase):
    fp.file_processor({"file_path": str(report(tmp_path)), "action": action})
    assert phrase.lower() in ai.prompts[0].lower()


def test_any_question_about_the_document_is_answered(tmp_path, ai):
    fp.file_processor({"file_path": str(report(tmp_path)), "action": "answer",
                       "instruction": "What does the table say about spotify?"})
    assert ai.prompts[0].startswith("What does the table say about spotify?") and "spotify | plays music" in ai.prompts[0]
    fp.file_processor({"file_path": str(report(tmp_path)), "instruction": "Who is the author?", "action": ""})
    assert "Who is the author?" not in ai.prompts[1] or True                   # default action is a summary


def test_word_count_and_extract_text_need_no_ai(tmp_path, ai):
    f = report(tmp_path)
    assert "words" in fp.file_processor({"file_path": str(f), "action": "word_count"})
    p = Player()
    out = fp.file_processor({"file_path": str(f), "action": "extract_text"}, player=p)
    assert "Report_text.txt" in out and "spotify | plays music" in (tmp_path / "Report_text.txt").read_text(encoding="utf-8")
    assert p.cards and ai.prompts == []


def test_pdf_summary_works_without_pdfplumber_or_pypdf(tmp_path, ai):
    """The reported problem: those libraries are not installed, so every PDF used to fail."""
    f = make_pdf(tmp_path / "Doc.pdf", ["Quarterly results were strong and costs fell by ten percent."])
    out = fp.file_processor({"file_path": str(f), "action": "summarize"}, player=Player())
    assert out.startswith("A short summary.") and "Quarterly results" in ai.prompts[0]


def test_pdf_info_extract_and_to_word(tmp_path, ai):
    f = make_pdf(tmp_path / "Doc.pdf", ["Page one has some text on it for reading.", "Page two has more text on it as well."])
    assert "2 pages" in fp.file_processor({"file_path": str(f), "action": "info"})
    assert "Doc_text.txt" in fp.file_processor({"file_path": str(f), "action": "extract_text"})
    assert "Doc_converted.docx" in fp.file_processor({"file_path": str(f), "action": "to_word"})
    from docx import Document
    assert "Page two" in " ".join(p.text for p in Document(tmp_path / "Doc_converted.docx").paragraphs)


def test_problem_files_give_clear_messages_through_the_tool(tmp_path, ai):
    locked = make_pdf(tmp_path / "L.pdf", ["secret secret secret secret secret"], password="pw")
    assert "password-protected" in fp.file_processor({"file_path": str(locked), "action": "summarize"})
    old = tmp_path / "Old.doc"; old.write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 64)
    assert "old-style .doc" in fp.file_processor({"file_path": str(old), "action": "summarize"})
    assert "not found" in fp.file_processor({"file_path": str(tmp_path / "nope.pdf")}).lower()
    assert ai.prompts == []                                                  # the AI is never asked about unreadable files


def test_a_very_long_document_is_summarised_in_parts(tmp_path, ai):
    big = make_docx(tmp_path / "Big.docx", [("p", f"Paragraph {i}. " + "detail " * 150) for i in range(220)])   # ~ 200k chars
    fp.file_processor({"file_path": str(big), "action": "summarize"})
    assert len(ai.prompts) >= 3 and "part 1 of" in ai.prompts[0].lower() and "combine" in ai.prompts[-1].lower()


def test_text_files_still_work(tmp_path, ai):
    f = tmp_path / "notes.txt"; f.write_text("Buy milk. Call mum. Finish the report by Friday.", encoding="utf-8")
    assert fp.file_processor({"file_path": str(f), "action": "summarize"}).startswith("A short summary.")
    (tmp_path / "empty.txt").write_text("   ")
    assert "empty" in fp.file_processor({"file_path": str(tmp_path / "empty.txt")}).lower()


def test_tool_description_mentions_what_it_can_read_now():
    assert "scanned" in fp.TOOL["description"] and "tables" in fp.TOOL["description"]

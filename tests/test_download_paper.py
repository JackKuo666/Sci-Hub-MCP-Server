import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sci_hub_search import (
    download_paper,
    extract_pdf_url_from_html,
    get_scihub_base_urls,
    search_paper_by_title,
    search_papers_by_keyword,
)


PAPER_HTML = b"""
<html>
  <head>
    <meta name="citation_title" content="The Oligopoly of Academic Publishers in the Digital Era">
    <meta name="citation_author" content="Lariviere, Vincent">
    <meta name="citation_author" content="Haustein, Stefanie">
    <meta name="citation_publication_date" content="2015">
    <meta name="citation_doi" content="10.1371/journal.pone.0127502">
    <meta name="citation_pdf_url" content="/storage/test/article.pdf">
  </head>
  <body>
    <object data="/storage/test/article.pdf#view=FitH" type="application/pdf"></object>
  </body>
</html>
"""


class FakeResponse:
    def __init__(self, content, status_code=200, headers=None, url="https://example.test/file.pdf"):
        self.content = content
        self.status_code = status_code
        self.headers = headers or {"Content-Type": "application/pdf"}
        self.url = url
        self.text = content.decode("utf-8", errors="replace")

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class DownloadPaperTests(unittest.TestCase):
    def test_get_scihub_base_urls_uses_env_base_url(self):
        with patch.dict("os.environ", {"SCIHUB_BASE_URL": "https://sci-hub.su/"}, clear=False):
            base_urls = get_scihub_base_urls()

        self.assertEqual(base_urls, ["https://sci-hub.su"])

    def test_extract_pdf_url_from_html_reads_citation_pdf_url(self):
        html = b"""
        <html>
          <head>
            <meta name="citation_pdf_url" content="/storage/test/article.pdf">
          </head>
          <body>
            <object data="/storage/test/fallback.pdf#view=FitH" type="application/pdf"></object>
          </body>
        </html>
        """

        pdf_url = extract_pdf_url_from_html(html, "https://sci-hub.su")

        self.assertEqual(pdf_url, "https://sci-hub.su/storage/test/article.pdf")

    def test_download_paper_writes_pdf_bytes_from_fetch(self):
        pdf_bytes = b"%PDF-1.4\nfake test pdf\n%%EOF"

        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "paper.pdf"

            with patch("sci_hub_search.requests.get", return_value=FakeResponse(pdf_bytes)):
                result = download_paper("https://example.test/paper.pdf", str(output_path))

            self.assertTrue(result)
            self.assertEqual(output_path.read_bytes(), pdf_bytes)

    def test_search_paper_by_title_posts_directly_to_scihub_base_url(self):
        post_calls = []

        def fake_post(url, data, timeout, verify, allow_redirects):
            post_calls.append((url, data, timeout, verify, allow_redirects))
            return FakeResponse(PAPER_HTML, headers={"Content-Type": "text/html"})

        with patch.dict("os.environ", {"SCIHUB_BASE_URL": "https://sci-hub.su/"}, clear=False):
            with patch("sci_hub_search.requests.post", side_effect=fake_post):
                with patch("sci_hub_search.requests.get", side_effect=AssertionError("CrossRef should not be used")):
                    result = search_paper_by_title("The Oligopoly of Academic Publishers in the Digital Era")

        self.assertEqual(post_calls[0][0], "https://sci-hub.su/")
        self.assertEqual(post_calls[0][1], {"request": "The Oligopoly of Academic Publishers in the Digital Era"})
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["doi"], "10.1371/journal.pone.0127502")
        self.assertEqual(result["pdf_url"], "https://sci-hub.su/storage/test/article.pdf")

    def test_search_papers_by_keyword_uses_direct_scihub_query(self):
        with patch.dict("os.environ", {"SCIHUB_BASE_URL": "sci-hub.su"}, clear=False):
            with patch("sci_hub_search.requests.post", return_value=FakeResponse(PAPER_HTML, headers={"Content-Type": "text/html"})):
                with patch("sci_hub_search.requests.get", side_effect=AssertionError("CrossRef should not be used")):
                    results = search_papers_by_keyword("Oligopoly Academic Publishers Digital Era", num_results=10)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "success")
        self.assertEqual(results[0]["title"], "The Oligopoly of Academic Publishers in the Digital Era")


if __name__ == "__main__":
    unittest.main()

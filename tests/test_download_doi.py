import os
from sci_hub_search import search_paper_by_doi, download_paper
import os

# Test DOI
DOI = "10.1103/PhysRevD.53.5496"
# Prefer the working mirror
PREFERRED_HOST = 'sci-hub.box'


def main():
    print(f"Searching for DOI: {DOI} (preferred host: {PREFERRED_HOST})")
    res = search_paper_by_doi(DOI, preferred_host=PREFERRED_HOST)
    print("Search result:", res)

    if res.get('status') != 'success':
        print("Paper not found or search error.")
        return

    pdf_url = res.get('pdf_url')
    if not pdf_url:
        print("No PDF URL found in search result.")
        return

    out_dir = "downloads"
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"paper_{DOI.replace('/', '_')}.pdf")
    print(f"Attempting to download PDF from: {pdf_url}\nSaving to: {out_path}")

    ok = download_paper(pdf_url, out_path)
    if ok:
        print(f"Download succeeded: {out_path}")
    else:
        print("Download failed")

if __name__ == '__main__':
    main()

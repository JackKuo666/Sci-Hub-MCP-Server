import re
import os
import urllib3
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse

# 禁用 HTTPS 证书验证警告
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

SCIHUB_BASE_URL_ENV = "SCIHUB_BASE_URL"
DEFAULT_SCIHUB_BASE_URL = "https://sci-hub.su"
REQUEST_TIMEOUT_SECONDS = 30


def normalize_scihub_base_url(base_url):
    normalized = base_url.strip()
    if not normalized.startswith(("http://", "https://")):
        normalized = f"https://{normalized}"
    normalized = normalized.strip("/")
    parsed = urlparse(normalized)
    return f"{parsed.scheme}://{parsed.netloc}"


def get_scihub_base_urls():
    configured_base_url = os.environ.get(SCIHUB_BASE_URL_ENV)
    if configured_base_url:
        return [normalize_scihub_base_url(configured_base_url)]
    return [DEFAULT_SCIHUB_BASE_URL]


def normalize_pdf_url(pdf_url, base_url):
    pdf_url = pdf_url.strip().split("#", 1)[0]
    return urljoin(f"{base_url}/", pdf_url)


def extract_pdf_url_from_html(html, base_url):
    soup = BeautifulSoup(html, "html.parser")
    meta = soup.find("meta", attrs={"name": "citation_pdf_url"})
    if meta and meta.get("content"):
        return normalize_pdf_url(meta["content"], base_url)

    for selector, attribute in (("object", "data"), ("iframe", "src"), ("embed", "src")):
        tag = soup.find(selector)
        if tag and tag.get(attribute):
            return normalize_pdf_url(tag[attribute], base_url)

    for link in soup.find_all("a", href=True):
        if ".pdf" in link["href"].lower():
            return normalize_pdf_url(link["href"], base_url)

    return None


def extract_paper_metadata(html):
    soup = BeautifulSoup(html, "html.parser")

    def meta_content(name):
        tag = soup.find("meta", attrs={"name": name})
        return tag.get("content", "") if tag else ""

    authors = [tag.get("content", "") for tag in soup.find_all("meta", attrs={"name": "citation_author"})]
    return {
        "doi": meta_content("citation_doi"),
        "title": meta_content("citation_title"),
        "author": ", ".join(author for author in authors if author),
        "year": meta_content("citation_publication_date"),
    }


def create_scihub_instance():
    """Return configured Sci-Hub base URLs for backwards-compatible callers."""
    return get_scihub_base_urls()


def build_paper_result(identifier, html, base_url):
    pdf_url = extract_pdf_url_from_html(html, base_url)
    if not pdf_url:
        return None

    metadata = extract_paper_metadata(html)
    return {
        'doi': metadata.get('doi') or identifier,
        'pdf_url': pdf_url,
        'status': 'success',
        'title': metadata.get('title', ''),
        'author': metadata.get('author', ''),
        'year': metadata.get('year', '')
    }


def search_paper_by_doi(doi):
    """通过 DOI 在 Sci-Hub 上搜索论文"""
    for base_url in get_scihub_base_urls():
        try:
            url = f"{base_url}/{doi}"
            response = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS, verify=False)
            response.raise_for_status()
            result = build_paper_result(doi, response.content, base_url)
            if result:
                result['doi'] = doi
                return result
        except Exception as e:
            print(f"搜索出错: {str(e)}")

    return {
        'doi': doi,
        'status': 'not_found'
    }


def search_paper_by_query(query):
    """Search Sci-Hub directly using its homepage request form."""
    for base_url in get_scihub_base_urls():
        try:
            response = requests.post(
                f"{base_url}/",
                data={'request': query},
                timeout=REQUEST_TIMEOUT_SECONDS,
                verify=False,
                allow_redirects=True,
            )
            response.raise_for_status()
            result = build_paper_result(query, response.content, base_url)
            if result:
                return result
        except Exception as e:
            print(f"搜索出错: {str(e)}")

    return {
        'query': query,
        'status': 'not_found'
    }


def search_paper_by_title(title):
    """通过标题在 Sci-Hub 上搜索论文"""
    result = search_paper_by_query(title)
    if result.get('status') == 'success':
        return result

    return {
        'title': title,
        'status': 'not_found'
    }

def search_papers_by_keyword(keyword, num_results=10):
    """通过关键词搜索论文，返回元数据列表"""
    if num_results < 1:
        return []

    result = search_paper_by_query(keyword)
    if result.get('status') == 'success':
        return [result]

    return []

def download_paper(pdf_url, output_path):
    """下载论文 PDF"""
    try:
        response = requests.get(pdf_url, timeout=REQUEST_TIMEOUT_SECONDS, verify=False)
        response.raise_for_status()
        pdf_bytes = response.content
        content_type = response.headers.get("Content-Type", "")
        if "pdf" not in content_type.lower() and not pdf_bytes.startswith(b"%PDF"):
            return False

        with open(output_path, 'wb') as file:
            file.write(pdf_bytes)
        return True
    except Exception as e:
        print(f"下载出错: {str(e)}")
        return False


if __name__ == "__main__":
    print("Sci-Hub 论文搜索测试\n")

    # 1. DOI 搜索测试
    print("1. 通过 DOI 搜索论文")
    test_doi = "10.1002/jcad.12075"  # 一篇神经科学相关的论文
    result = search_paper_by_doi(test_doi)
    
    if result['status'] == 'success':
        print(f"标题: {result['title']}")
        print(f"作者: {result['author']}")
        print(f"年份: {result['year']}")
        print(f"PDF URL: {result['pdf_url']}")
        
        # 尝试下载论文
        output_file = f"paper_{test_doi.replace('/', '_')}.pdf"
        if download_paper(result['pdf_url'], output_file):
            print(f"论文已下载到: {output_file}")
        else:
            print("论文下载失败")
    else:
        print(f"未找到 DOI 为 {test_doi} 的论文")

    # 2. 标题搜索测试
    print("\n2. 通过标题搜索论文")
    test_title = "Choosing Assessment Instruments for Posttraumatic Stress Disorder Screening and Outcome Research"
    result = search_paper_by_title(test_title)
    
    if result['status'] == 'success':
        print(f"DOI: {result['doi']}")
        print(f"作者: {result['author']}")
        print(f"年份: {result['year']}")
        print(f"PDF URL: {result['pdf_url']}")
    else:
        print(f"未找到标题为 '{test_title}' 的论文")

    # 3. 关键词搜索测试
    print("\n3. 通过关键词搜索论文")
    test_keyword = "artificial intelligence medicine 2023"
    papers = search_papers_by_keyword(test_keyword, num_results=3)
    
    for i, paper in enumerate(papers, 1):
        print(f"\n论文 {i}:")
        print(f"标题: {paper['title']}")
        print(f"DOI: {paper['doi']}")
        print(f"作者: {paper['author']}")
        print(f"年份: {paper['year']}")
        if paper.get('pdf_url'):
            print(f"PDF URL: {paper['pdf_url']}")

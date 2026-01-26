from scihub import SciHub
import re
import os
import urllib3
import requests

# 禁用 HTTPS 证书验证警告
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

def create_scihub_instance():
    """创建 SciHub 实例并配置"""
    sh = SciHub()
    sh.timeout = 30  # 增加超时时间到 30 秒
    return sh

def search_paper_by_doi(doi, preferred_host: str = None):
    """通过 DOI 在 Sci-Hub 上搜索论文

    Args:
        doi (str): DOI string to search for.
        preferred_host (str, optional): If provided, insert this host (e.g. 'sci-hub.box')
            at the front of the Sci-Hub host list to try it first.
    """
    sh = create_scihub_instance()

    # If a preferred host is provided, ensure it is tried first
    try:
        if preferred_host:
            # SciHub uses plain hostnames in available_base_url_list
            host = preferred_host
            if preferred_host.startswith('http'):
                # strip scheme if user passed full URL
                host = preferred_host.split('://', 1)[1].rstrip('/')
            if host not in sh.available_base_url_list:
                sh.available_base_url_list.insert(0, host)
            sh.current_base_url_index = 0

        result = sh.fetch(doi)
        return {
            'doi': doi,
            'pdf_url': result['url'],
            'status': 'success',
            'title': result.get('title', ''),
            'author': result.get('author', ''),
            'year': result.get('year', '')
        }
    except Exception as e:
        # If a preferred host was specified, try a direct HTML scrape of that host
        print(f"搜索出错: {str(e)}")
        if preferred_host:
            try:
                import requests
                from bs4 import BeautifulSoup
                host = preferred_host
                if preferred_host.startswith('http'):
                    host = preferred_host.split('://', 1)[1].rstrip('/')
                url = f'https://{host}/{doi}'
                print(f"Attempting direct scrape of {url}")
                r = requests.get(url, timeout=30, verify=False)
                if r.status_code == 200:
                    s = BeautifulSoup(r.text, 'html.parser')
                    # check iframe/embed/a tags for pdf links
                    iframe = s.find('iframe')
                    if iframe and iframe.get('src'):
                        pdf_path = iframe['src']
                    else:
                        emb = s.find('embed')
                        pdf_path = emb['src'] if emb and emb.get('src') else None
                    if not pdf_path:
                        for a in s.find_all('a'):
                            href = a.get('href')
                            if href and href.endswith('.pdf'):
                                pdf_path = href
                                break
                    if pdf_path:
                        # make absolute if necessary
                        if pdf_path.startswith('/'):
                            pdf_url = f'https://{host}{pdf_path}'
                        elif pdf_path.startswith('http'):
                            pdf_url = pdf_path
                        else:
                            pdf_url = f'https://{host}/{pdf_path}'
                        return {
                            'doi': doi,
                            'pdf_url': pdf_url,
                            'status': 'success',
                            'title': '',
                            'author': '',
                            'year': ''
                        }
            except Exception as e2:
                print(f"Preferred-host scrape failed: {e2}")

        return {
            'doi': doi,
            'status': 'not_found'
        }

def search_paper_by_title(title):
    """通过标题在 Sci-Hub 上搜索论文"""
    # 由于 SciHub 包不支持 search 方法，我们改用 DOI 搜索
    # 首先尝试从 CrossRef 获取 DOI
    try:
        url = f"https://api.crossref.org/works?query.title={title}&rows=1"
        response = requests.get(url)
        if response.status_code == 200:
            data = response.json()
            if data['message']['items']:
                doi = data['message']['items'][0]['DOI']
                return search_paper_by_doi(doi)
    except Exception as e:
        print(f"CrossRef 搜索出错: {str(e)}")
    
    return {
        'title': title,
        'status': 'not_found'
    }

def search_papers_by_keyword(keyword, num_results=10):
    """通过关键词搜索论文，返回元数据列表"""
    # 使用 CrossRef API 进行搜索
    papers = []
    try:
        url = f"https://api.crossref.org/works?query={keyword}&rows={num_results}"
        response = requests.get(url)
        if response.status_code == 200:
            data = response.json()
            for item in data['message']['items']:
                doi = item.get('DOI')
                if doi:
                    result = search_paper_by_doi(doi)
                    if result['status'] == 'success':
                        papers.append(result)
    except Exception as e:
        print(f"搜索出错: {str(e)}")
    
    return papers

def download_paper(pdf_url, output_path):
    """下载论文 PDF

    Robustly download a PDF URL. If the installed SciHub client exposes a
    `download` method, use it; otherwise fall back to a direct HTTP GET.
    """
    sh = SciHub()
    try:
        if hasattr(sh, 'download'):
            sh.download(pdf_url, output_path)
            return True
        else:
            # Fallback to requests
            import requests
            if pdf_url.startswith('/'):
                # No host provided; this should not normally happen but handle safely
                raise ValueError('Relative PDF URL provided without host')
            r = requests.get(pdf_url, stream=True, timeout=60, verify=False)
            if r.status_code == 200:
                with open(output_path, 'wb') as f:
                    for chunk in r.iter_content(8192):
                        f.write(chunk)
                return True
            else:
                print(f"下载失败: HTTP {r.status_code}")
                return False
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


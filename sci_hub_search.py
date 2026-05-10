import logging
import urllib3
import requests
from bs4 import BeautifulSoup

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logging.basicConfig()
logger = logging.getLogger('scihub')
logger.setLevel(logging.DEBUG)

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64; rv:149.0) Gecko/20100101 Firefox/149.0'
}
SCIHUB_URLS = ["sci-hub.ru"]
RETRY_TIMES = 3


class SciHub:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers = HEADERS
        self.urls = SCIHUB_URLS
        self.current_idx = 0
        self.tries = 0

    @property
    def base_url(self):
        return f'https://{self.urls[self.current_idx]}/'

    def _next_url(self):
        self.current_idx += 1
        if self.current_idx >= len(self.urls):
            raise Exception("No more Sci-Hub mirrors available")

    def fetch(self, identifier, retries=RETRY_TIMES):
        for attempt in range(retries):
            self.tries += 1
            logger.info(f'{self.tries} Downloading with {self.base_url}')
            try:
                url = self._get_direct_url(identifier)
                if url is None:
                    self._next_url()
                    continue

                logger.info(f'direct_url = {url}')
                res = self.session.get(url, verify=False, timeout=30)

                content_type = res.headers.get('Content-Type', '')
                if 'application/pdf' not in content_type and not url.lower().endswith('.pdf'):
                    logger.error('CAPTCHA needed')
                    self._next_url()
                    continue

                return {'pdf': res.content, 'url': url}

            except requests.exceptions.ConnectionError:
                logger.error(f'{self.urls[self.current_idx]} cannot access, changing')
                self._next_url()
            except requests.exceptions.RequestException as e:
                return {'err': f'Failed to fetch {identifier}: {e}'}

        raise Exception(f"Failed after {retries} retries")

    def _get_direct_url(self, identifier):
        id_type = self._classify(identifier)
        if id_type == 'url-direct':
            return identifier
        return self._search_direct_url(identifier)

    def _search_direct_url(self, identifier):
        logger.debug(f'Pinging {self.base_url}')
        try:
            ping = self.session.get(self.base_url, timeout=5, verify=False)
            if ping.status_code != 200:
                logger.error(f'Server {self.base_url} is down')
                return None
        except requests.exceptions.RequestException:
            logger.error(f'Server {self.base_url} is down')
            return None

        logger.info(f'Server {self.base_url} is up')
        url = self.base_url + identifier
        logger.info(f'scihub url {url}')
        res = self.session.get(url, verify=False, timeout=15)

        logger.debug('Scraping scihub site')
        s = BeautifulSoup(res.content, 'html.parser')
        for tag_name in ('iframe', 'object', 'embed'):
            tag = s.find(tag_name)
            if tag:
                src = tag.get('src') or tag.get('data')
                if src:
                    logger.info(f'{tag_name} found in scihub\'s html')
                    if src.startswith('//'):
                        return 'https:' + src
                    if src.startswith('/'):
                        return 'https://' + self.urls[self.current_idx] + src
                    return src
        return None

    def _classify(self, identifier):
        if identifier.startswith('http://') or identifier.startswith('https://'):
            return 'url-direct' if identifier.endswith('pdf') else 'url-non-direct'
        elif identifier.isdigit():
            return 'pmid'
        return 'doi'


def search_paper_by_doi(doi):
    """Search for a paper on Sci-Hub by DOI"""
    sh = SciHub()
    try:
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
        print(f"Search error: {str(e)}")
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
    """下载论文 PDF"""
    try:
        # Strip anchor fragments (e.g. #navpanes=0&view=FitH)
        url = pdf_url.split('#')[0]
        r = requests.get(url, verify=False, timeout=30,
                         headers={'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/115.0'})
        if r.status_code == 200 and len(r.content) > 100:
            with open(output_path, 'wb') as f:
                f.write(r.content)
            return True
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


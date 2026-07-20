# daily_report_fetcher.py
# 每日18:00自动抓取指定板块研报并生成AI摘要
# 配合 GitHub Actions 实现完全自动化

import os
import re
import time
import json
import requests
from datetime import datetime, timedelta
from bs4 import BeautifulSoup
from urllib.parse import urljoin
import glob
import subprocess

# ================== 配置 ==================
# 关注的板块ID（东方财富行业研报分类）
TARGET_SECTORS = {
    "证券Ⅱ": 473,
    "银行Ⅱ": 474,   # 待验证
    "保险Ⅱ": 475,   # 待验证
}

PDF_FOLDER = "data/pdfs/"
MAX_REPORTS_PER_SECTOR = 10
MAX_TOTAL = 20
# ==========================================

def fetch_report_list(hyid, limit=10):
    """获取指定行业板块的研报列表"""
    url = f"https://data.eastmoney.com/report/industry.jshtml?hyid={hyid}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://data.eastmoney.com/report/"
    }
    
    try:
        resp = requests.get(url, headers=headers, timeout=15)
        resp.encoding = "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")
        
        reports = []
        table = soup.find("table", class_="table")
        if not table:
            items = soup.find_all("div", class_="report-item")
            for item in items[:limit]:
                title_tag = item.find("a")
                if title_tag:
                    title = title_tag.text.strip()
                    link = title_tag.get("href")
                    if link and not link.startswith("http"):
                        link = "https://data.eastmoney.com" + link
                    pub_date = item.find("span", class_="date")
                    date_str = pub_date.text.strip() if pub_date else ""
                    reports.append({
                        "title": title,
                        "url": link,
                        "date": date_str,
                        "source": "eastmoney"
                    })
        else:
            rows = table.find_all("tr")[1:]
            for row in rows[:limit]:
                cols = row.find_all("td")
                if len(cols) >= 3:
                    title_tag = cols[0].find("a")
                    title = title_tag.text.strip() if title_tag else cols[0].text.strip()
                    link = title_tag.get("href") if title_tag else None
                    if link and not link.startswith("http"):
                        link = "https://data.eastmoney.com" + link
                    date_str = cols[-1].text.strip()
                    reports.append({
                        "title": title,
                        "url": link,
                        "date": date_str,
                        "source": "eastmoney"
                    })
        return reports[:limit]
    except Exception as e:
        print(f"获取板块 {hyid} 失败: {e}")
        return []

def get_pdf_url(report_url):
    """从研报详情页获取PDF下载链接"""
    if not report_url:
        return None
    try:
        headers = {"User-Agent": "Mozilla/5.0"}
        resp = requests.get(report_url, headers=headers, timeout=10)
        resp.encoding = "utf-8"
        pdf_patterns = [
            r'href="([^"]*\.pdf)"',
            r'url\s*[:=]\s*"([^"]*\.pdf)"',
            r'data-url="([^"]*\.pdf)"',
        ]
        for pattern in pdf_patterns:
            match = re.search(pattern, resp.text, re.IGNORECASE)
            if match:
                pdf_url = match.group(1)
                if not pdf_url.startswith("http"):
                    pdf_url = urljoin(report_url, pdf_url)
                return pdf_url
        return None
    except Exception as e:
        print(f"获取PDF链接失败: {e}")
        return None

def download_pdf(pdf_url, save_path):
    """下载PDF文件"""
    if not pdf_url:
        return False
    try:
        headers = {"User-Agent": "Mozilla/5.0"}
        resp = requests.get(pdf_url, headers=headers, timeout=30, stream=True)
        if resp.status_code == 200:
            with open(save_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    f.write(chunk)
            return True
    except Exception as e:
        print(f"下载失败: {e}")
    return False

def clean_old_pdfs(days=30):
    """清理超过指定天数的旧PDF"""
    cutoff = datetime.now() - timedelta(days=days)
    for pdf_file in glob.glob(os.path.join(PDF_FOLDER, "*.pdf")):
        mtime = datetime.fromtimestamp(os.path.getmtime(pdf_file))
        if mtime < cutoff:
            os.remove(pdf_file)
            print(f"已清理旧文件: {os.path.basename(pdf_file)}")

def fetch_hot_sectors():
    """获取当日热点板块（涨幅前5）作为补充"""
    try:
        import akshare as ak
        df = ak.stock_board_industry_name_em()
        df = df.sort_values("change", ascending=False)
        hot_sectors = df.head(5)["名称"].tolist()
        return hot_sectors
    except ImportError:
        print("akshare未安装，跳过热点板块")
        return []
    except Exception as e:
        print(f"获取热点板块失败: {e}")
        return []

def main():
    print(f"========== {datetime.now()} 开始运行 ==========")
    
    os.makedirs(PDF_FOLDER, exist_ok=True)
    
    all_reports = []
    
    for sector_name, hyid in TARGET_SECTORS.items():
        print(f"正在获取 {sector_name} (ID:{hyid}) ...")
        reports = fetch_report_list(hyid, MAX_REPORTS_PER_SECTOR)
        print(f"  获取到 {len(reports)} 份")
        all_reports.extend(reports)
        time.sleep(0.5)
    
    if len(all_reports) < 10:
        print("研报数量不足10份，尝试获取热点板块...")
        hot_sectors = fetch_hot_sectors()
        print(f"当前已获取 {len(all_reports)} 份研报")
    
    seen_titles = set()
    unique_reports = []
    for r in all_reports:
        if r['title'] not in seen_titles:
            seen_titles.add(r['title'])
            unique_reports.append(r)
    all_reports = unique_reports[:MAX_TOTAL]
    
    print(f"共获取 {len(all_reports)} 份研报，开始下载...")
    
    downloaded = 0
    for i, report in enumerate(all_reports):
        safe_title = re.sub(r'[\\/*?:"<>|]', "_", report['title'])
        filename = f"{datetime.now().strftime('%Y%m%d')}_{safe_title}.pdf"
        filepath = os.path.join(PDF_FOLDER, filename)
        
        if os.path.exists(filepath):
            print(f"  已存在: {filename}")
            downloaded += 1
            continue
        
        print(f"  正在下载: {report['title']} ...")
        pdf_url = get_pdf_url(report['url']) if report.get('url') else None
        if pdf_url and download_pdf(pdf_url, filepath):
            downloaded += 1
            print(f"    ✅ 下载成功")
        else:
            print(f"    ❌ 下载失败")
        time.sleep(1)
    
    print(f"下载完成: {downloaded}/{len(all_reports)}")
    clean_old_pdfs(30)
    
    print("正在生成AI摘要...")
    try:
        subprocess.run(["python", "llm_summarizer.py"], check=True)
        print("✅ AI摘要生成完成")
    except Exception as e:
        print(f"AI摘要生成失败: {e}")
    
    print(f"========== 运行结束 ==========")

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
电子元器件采购表实机核价与 SKU 全维度核验脚本。

设计约束（Why）：
1. Windows 下通过 subprocess 调用 opencli.cmd 时，cmd.exe 会把 URL 中的 `&` 解释为命令分隔符，
   导致淘宝/天猫带 `&skuId=` 的链接被截断。本脚本先用不含 `&` 的入口页建立会话，再在页面内通过
   `location.href = atob(...)` 跳转，从根源避免参数截断。
2. 淘宝/天猫多维 SKU（颜色、公/母、长度、线材规格）容易在采购表中漏写，脚本强制抓取页面所有
   已选中 SKU 文本并与表内单价并列输出，便于快速发现漏项与涨价。
"""

from __future__ import annotations

import argparse
import base64
import json
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import openpyxl

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

OPENCLI_BIN = "opencli.cmd" if sys.platform == "win32" else "opencli"


def run_opencli(args: list[str], timeout: int = 30) -> dict[str, Any]:
    """调用 OpenCLI 并解析 JSON 返回；失败时显式保留错误信息，不静默吞错。"""
    proc = subprocess.run(
        [OPENCLI_BIN, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )
    stdout = proc.stdout.strip()
    if not stdout:
        return {"ok": False, "error": proc.stderr.strip() or f"exit={proc.returncode}"}
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"JSON 解析失败: {exc}; raw={stdout[:200]}"}


def read_bom_rows(excel_path: Path, sheet_name: str | None = None) -> list[dict[str, Any]]:
    """从采购表提取带超链接的采购行（兼容标准 9 列采购表布局）。"""
    wb = openpyxl.load_workbook(excel_path, data_only=False)
    ws = wb[sheet_name] if sheet_name else wb.active

    # 通过表头动态定位关键列，兼容列序微调
    headers: dict[int, str] = {}
    for c in range(1, ws.max_column + 1):
        val = ws.cell(1, c).value
        if val is not None:
            headers[c] = str(val).strip()

    def find_col(keywords: tuple[str, ...], fallback: int) -> int:
        for c, text in headers.items():
            if any(k in text for k in keywords):
                return c
        return fallback

    col_seq = find_col(("序号",), 1)
    col_name = find_col(("名称", "品名"), 2)
    col_pkg = find_col(("封装", "型号", "规格"), 3)
    col_link = find_col(("链接", "网址"), 4)
    col_qty = find_col(("数量",), 5)
    col_price = find_col(("单价",), 6)

    rows: list[dict[str, Any]] = []
    for r in range(2, ws.max_row + 1):
        name = ws.cell(r, col_name).value
        link_cell = ws.cell(r, col_link)
        url = link_cell.hyperlink.target if link_cell.hyperlink else None
        if not name and not url:
            continue
        # 跳过总计/签字等非采购明细行
        if isinstance(name, str) and any(k in name for k in ("总计", "合计", "签字")):
            continue
        rows.append(
            {
                "row": r,
                "seq": ws.cell(r, col_seq).value,
                "name": str(name or "").strip(),
                "spec": str(ws.cell(r, col_pkg).value or "").strip(),
                "qty": ws.cell(r, col_qty).value,
                "table_price": ws.cell(r, col_price).value,
                "url": url or "",
            }
        )
    return rows


def detect_platform(url: str) -> str:
    if "taobao.com" in url or "tmall.com" in url:
        return "taobao"
    if "szlcsc.com" in url:
        return "lcsc"
    return "other"


def inspect_taobao(session: str, url: str, wait_sec: float) -> dict[str, Any]:
    """在已有会话中通过 Base64 跳转淘宝/天猫商品页，提取实时价、全部选中 SKU 与运费。"""
    b64 = base64.b64encode(url.encode("utf-8")).decode("ascii")
    nav_res = run_opencli(["browser", "eval", "--session", session, f"location.href = atob('{b64}')"])
    if not nav_res.get("ok"):
        return {"status": "nav_error", "error": nav_res.get("error")}

    time.sleep(wait_sec)
    # 压缩为单行 JS，防止 Windows .cmd 批处理参数截断换行
    js = (
        "(() => {"
        " const t = document.body.innerText.replace(/\\s+/g, ' ');"
        " const prices = t.match(/￥\\s*[0-9]+\\.?[0-9]*/g) || [];"
        " const ignore = new Set(['宝贝','用户评价','参数','图文详情','参数信息','本店推荐']);"
        " const sel = Array.from(document.querySelectorAll('[class*=\"Selected\"], [class*=\"selected\"], [data-is-selected=\"true\"]'))"
        "   .map(e => (e.innerText || '').replace(/\\s+/g, ' ').trim())"
        "   .filter(x => x && x.length < 60 && !ignore.has(x));"
        " const ship = (t.match(/快递[：:]\\s*[^\\s]+|免运费|包邮/) || [''])[0];"
        " const offShelf = /下架|不存在|已售罄|暂无库存/.test(t.slice(0, 600));"
        " const riskControl = /滑块|人机验证|访问受限|安全校验|请完成验证|punish/i.test(document.title + ' ' + t.slice(0, 600)) || /punish|sec\\.taobao/i.test(location.href);"
        " return {title: document.title.slice(0, 50), prices: prices.slice(0, 3), ship, offShelf, riskControl, sel: [...new Set(sel)].slice(0, 8)};"
        "})()"
    )
    res = run_opencli(["browser", "eval", "--session", session, js])
    if not res.get("ok"):
        return {"status": "eval_error", "error": res.get("error")}
    data = res.get("data") or {}
    if data.get("riskControl"):
        return {
            "status": "risk_control",
            "live_prices": [],
            "selected_skus": [],
            "shipping": "",
            "page_title": data.get("title", ""),
        }
    return {
        "status": "off_shelf" if data.get("offShelf") else "ok",
        "live_prices": data.get("prices", []),
        "selected_skus": data.get("sel", []),
        "shipping": data.get("ship", ""),
        "page_title": data.get("title", ""),
    }


def inspect_lcsc(session: str, url: str, wait_sec: float) -> dict[str, Any]:
    """读取立创商城商品页编号、品牌与页面标题，确认链接有效且未下架。"""
    b64 = base64.b64encode(url.encode("utf-8")).decode("ascii")
    nav_res = run_opencli(["browser", "eval", "--session", session, f"location.href = atob('{b64}')"])
    if not nav_res.get("ok"):
        return {"status": "nav_error", "error": nav_res.get("error")}

    time.sleep(wait_sec)
    js = (
        "(() => {"
        " const t = document.body.innerText.replace(/\\s+/g, ' ');"
        " const code = (t.match(/商品编号\\s*(C\\d+)/) || ['',''])[1];"
        " const brand = (t.match(/品牌名称\\s*([^\\s]+)/) || ['',''])[1];"
        " const model = (t.match(/商品型号\\s*([^\\s]+)/) || ['',''])[1];"
        " const prices = t.match(/￥\\s*[0-9]+\\.?[0-9]*/g) || [];"
        " return {title: document.title.slice(0, 55), code, brand, model, prices: prices.slice(0, 4)};"
        "})()"
    )
    res = run_opencli(["browser", "eval", "--session", session, js])
    if not res.get("ok"):
        return {"status": "eval_error", "error": res.get("error")}
    data = res.get("data") or {}
    return {
        "status": "ok" if data.get("code") or data.get("title") else "empty",
        "lcsc_code": data.get("code", ""),
        "brand": data.get("brand", ""),
        "model": data.get("model", ""),
        "live_prices": data.get("prices", []),
        "page_title": data.get("title", ""),
    }


def parse_first_price(prices: list[str]) -> float | None:
    for p in prices:
        m = re.search(r"([0-9]+(?:\.[0-9]+)?)", p)
        if m:
            return float(m.group(1))
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="核对采购表实时单价、SKU 维度与链接有效性")
    parser.add_argument("excel", type=Path, help="待核对的 Excel 采购表路径")
    parser.add_argument("--sheet", default=None, help="工作表名称（默认活动表）")
    parser.add_argument("--session", default="bom_verify", help="OpenCLI 浏览器会话名")
    parser.add_argument("--window", default="foreground", choices=("foreground", "background"), help="浏览器窗口模式（默认 foreground 防风控）")
    parser.add_argument("--min-wait", type=float, default=8.0, help="淘宝单页随机最小等待秒数（默认 8.0）")
    parser.add_argument("--max-wait", type=float, default=15.0, help="淘宝单页随机最大等待秒数（默认 15.0）")
    parser.add_argument("--lcsc-wait", type=float, default=3.0, help="立创单页等待秒数（默认 3.0）")
    parser.add_argument("--json", action="store_true", dest="as_json", help="输出 JSON 格式")
    args = parser.parse_args()

    if args.max_wait < args.min_wait:
        args.max_wait = args.min_wait

    if not args.excel.exists():
        print(f"错误：找不到采购表文件 {args.excel}", file=sys.stderr)
        return 2

    rows = read_bom_rows(args.excel, args.sheet)
    if not rows:
        print("未在采购表中读取到有效采购行。")
        return 0

    # 用无 `&` 参数的入口页建立前台单会话，供后续 Base64 跳转复用
    open_res = run_opencli(["browser", "open", "https://www.taobao.com", "--session", args.session, "--window", args.window], timeout=40)
    if not open_res.get("ok"):
        print(f"错误：无法启动 OpenCLI 浏览器会话：{open_res.get('error')}", file=sys.stderr)
        return 1
    time.sleep(2.0)

    results: list[dict[str, Any]] = []
    risk_triggered = False
    try:
        for item in rows:
            url = item["url"]
            platform = detect_platform(url)
            if not url:
                check = {"status": "no_url"}
            elif platform == "taobao":
                if risk_triggered:
                    check = {"status": "skipped_after_risk_control"}
                else:
                    wait_sec = random.uniform(args.min_wait, args.max_wait)
                    check = inspect_taobao(args.session, url, wait_sec)
                    if check.get("status") == "risk_control":
                        risk_triggered = True
                        print("【风控熔断】检测到淘宝验证/风控页面，已立即停止后续淘宝链接核验。请在前台 Edge 窗口手动完成验证后再继续。", file=sys.stderr)
            elif platform == "lcsc":
                check = inspect_lcsc(args.session, url, args.lcsc_wait)
            else:
                check = {"status": "unsupported_platform"}

            live_val = parse_first_price(check.get("live_prices", []))
            diff_note = ""
            if platform == "taobao" and live_val is not None and isinstance(item["table_price"], (int, float)):
                delta = round(live_val - float(item["table_price"]), 4)
                diff_note = "一致" if abs(delta) < 1e-4 else f"差额 {delta:+.2f}"

            results.append({**item, "platform": platform, "diff_note": diff_note, "check": check})
    finally:
        # 触发风控时保留前台窗口供用户手动验证，正常结束时释放浏览器标签页租约
        if not risk_triggered:
            run_opencli(["browser", "close", "--session", args.session])

    if args.as_json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0

    print(f"# 采购表实机核价报告：{args.excel.name}\n")
    print("| 序号 | 名称 | 平台 | 表内单价 | 实时价/编号 | 核对结果 | 已选 SKU / 运费 |")
    print("| :---: | :--- | :---: | :---: | :--- | :---: | :--- |")
    for r in results:
        chk = r["check"]
        if r["platform"] == "taobao":
            live_str = chk.get("live_prices", ["-"])[0] if chk.get("live_prices") else "-"
            detail = " / ".join(chk.get("selected_skus", []))
            if chk.get("shipping"):
                detail = f"{detail}（{chk['shipping']}）" if detail else chk["shipping"]
            status_str = r["diff_note"] or chk.get("status", "")
        elif r["platform"] == "lcsc":
            live_str = f"{chk.get('brand', '')} {chk.get('lcsc_code', '')}".strip() or "-"
            detail = chk.get("model", "") or chk.get("page_title", "")
            status_str = "链接有效" if chk.get("status") == "ok" else chk.get("status", "")
        else:
            live_str, detail, status_str = "-", "", chk.get("status", "")

        print(f"| {r['seq']} | {r['name']} | {r['platform']} | {r['table_price']} | {live_str} | {status_str} | {detail} |")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

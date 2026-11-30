#!/usr/bin/env python3
"""Cloudflare 边缘缓存配置：为 mir2.notmmao.com/resources/* 建 Cache Rule 并验证。

用法（token 只走环境变量，不落盘、不进 git）：
    CF_TOKEN='***' D:/Python310/python.exe -I scripts/cf_setup_cache.py diagnose
    CF_TOKEN='***' D:/Python310/python.exe -I scripts/cf_setup_cache.py apply
    CF_TOKEN='***' D:/Python310/python.exe -I scripts/cf_setup_cache.py verify
    ... all     # 依次 diagnose → apply → verify

所需 token 权限（Zone 级，限定 notmmao.com）：
    Zone:Zone:Read + Zone:**Cache Settings**/Edit（缓存设置——不是「Cache Rules」，
    依据见下方 PERM_HINT；Page Rules 的 API 路由已下线, 无法用 token 读）

背景见记忆 cdn-static-resource-background / 本仓库 HANDOFF-PYSERVER。
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

API = "https://api.cloudflare.com/client/v4"
ZONE_NAME = "notmmao.com"
HOST = "mir2.notmmao.com"
PATH_PREFIX = "/resources/"
RULE_DESC = "CF边缘缓存游戏静态资源, TTL尊重源站 (2026-11-30)"
VERIFY_URLS = [
    f"https://{HOST}{PATH_PREFIX}Wav/001.wav",   # 大资源代表（源站 immutable 一年）
    f"https://{HOST}{PATH_PREFIX}resources.json",  # 清单（源站 max-age=300）
]
PERM_HINT = (
    "→ token 权限名是 Zone/「Cache Settings」(缓存设置)/Edit，不是「Cache Rules」！"
    "依据: cloudflare api-schemas openapi.yaml 中 updateZoneEntrypointRuleset 的 "
    "x-api-token-group 含 'Cache Settings Write'。另需 Zone/Zone/Read。"
)


def api(method: str, path: str, token: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"{API}{path}",
        method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        data=json.dumps(body).encode() if body is not None else None,
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {"success": False, "errors": [{"code": e.code, "message": str(e)}]}


def die(msg: str) -> None:
    print(msg)
    sys.exit(1)


def get_zone_id(token: str) -> str:
    data = api("GET", f"/zones?name={ZONE_NAME}", token)
    if not data.get("success") or not data.get("result"):
        die(f"查 zone 失败: {data.get('errors')}")
    return data["result"][0]["id"]


def show(title: str, data: dict) -> None:
    print(f"\n=== {title} ===")
    if not data.get("success"):
        errs = data.get("errors", [])
        print(f"读取失败/无权限: {errs}")
        codes = {str(e.get("code")) for e in errs if isinstance(e, dict)}
        if codes & {"9109", "10403", "10404", "10000"}:
            print(PERM_HINT)
        return
    print(json.dumps(data.get("result"), ensure_ascii=False, indent=2)[:4000])


# ---------- diagnose：找出 DYNAMIC 真凶 ----------

def diagnose(token: str, zone: str) -> None:
    # 旧式 Page Rules 的 API 已对 token 下线（10404），需在 Dashboard 肉眼查 Bypass
    show("Page Rules（API 已废弃, 10404=路由下线而非无权限; 请到 Dashboard 缓存→页面规则肉眼确认）",
         api("GET", f"/zones/{zone}/page_rules", token))
    # 官方端点（OpenAPI: getZoneEntrypointRuleset）：10003 = 尚无入口规则集, 不是权限问题
    show("Cache Rules 入口规则集（10003/空=尚未建规则, 属正常）",
         api("GET", f"/zones/{zone}/rulesets/phases/http_request_cache_settings/entrypoint", token))


# ---------- apply：建 /resources/* 的缓存规则 ----------

def expression_candidates() -> list[str]:
    """Free 计划 entitlement 依次降级: startswith(2024 新增) → matches(Business+) → contains(全计划).

    上一轮实测: matches 报 "not entitled ... Business plan or WAF Advanced"。
    contains 会匹配 /anything/resources/..., 本 zone 只有游戏一个应用, 精度足够。
    """
    return [
        f'(http.host eq "{HOST}" and http.request.uri.path startswith "{PATH_PREFIX}")',
        f'(http.host eq "{HOST}" and http.request.uri.path contains "{PATH_PREFIX}")',
    ]


def my_rule(expression: str) -> dict:
    # 规则对象格式取自官方 OpenAPI rulesets_Rule: expression/action/action_parameters
    return {
        "expression": expression,
        "description": RULE_DESC,
        "action": "set_cache_settings",
        "enabled": True,
        "action_parameters": {
            "cache": True,
            "edge_ttl": {"mode": "respect_origin"},
        },
    }


def apply_rule(token: str, zone: str) -> None:
    entry_url = f"/zones/{zone}/rulesets/phases/http_request_cache_settings/entrypoint"
    entry = api("GET", entry_url, token)
    create = not entry.get("success")
    existing: list = []
    if create:
        codes = {str(e.get("code")) for e in entry.get("errors", []) if isinstance(e, dict)}
        if not codes & {"10003"}:
            die(f"读取入口规则集异常: {entry.get('errors')}\n{PERM_HINT}")
    else:
        rs = entry["result"][0] if isinstance(entry["result"], list) else entry["result"]
        existing = rs.get("rules", [])
        if any(RULE_DESC in (r.get("description") or "") for r in existing):
            print("规则已存在，跳过创建。")
            return

    for expr in expression_candidates():
        if create:
            # 10003: 无入口规则集 → 官方创建方式 POST /zones/{zone}/rulesets (createZoneRuleset)
            body = {"kind": "zone", "phase": "http_request_cache_settings",
                    "name": "jootm2 static resources", "rules": [my_rule(expr)]}
            res = api("POST", f"/zones/{zone}/rulesets", token, body)
        else:
            # 已有入口规则集 → PUT upsert 追加, 不丢既有规则 (updateZoneEntrypointRuleset 仅支持 PUT)
            body = {"phase": "http_request_cache_settings", "rules": existing + [my_rule(expr)]}
            res = api("PUT", entry_url, token, body)
        if res.get("success"):
            rid = (res.get("result") or {}).get("id")
            print(f"Cache Rule 写入成功 (ruleset id={rid})，表达式:\n  {expr}")
            print("生效通常需 <60s, 稍后跑 verify。")
            return
        errs = " ".join(str(e.get("message", "")) for e in res.get("errors", []) if isinstance(e, dict))
        if "not entitled" in errs or "ComparisonOp" in errs:
            print(f"该表达式被拒({errs[:160]}), 尝试下一个降级方案…")
            continue
        die(f"创建失败: {res.get('errors')}\n{PERM_HINT}")


# ---------- verify：连打两次看 MISS → HIT ----------

def head_status(url: str) -> dict:
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "jootm2-verify/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        resp.read(64)  # 触发响应头读取，不拉全文件
        return {k.lower(): v for k, v in resp.getheaders()}


def verify(token: str | None, zone: str | None) -> None:
    for url in VERIFY_URLS:
        print(f"\n--- {url}")
        try:
            h1 = head_status(url)
            time.sleep(2)
            h2 = head_status(url)
        except Exception as e:
            print(f"请求失败: {e}")
            continue
        print(f"  1st cf-cache-status: {h1.get('cf-cache-status')}")
        print(f"  2nd cf-cache-status: {h2.get('cf-cache-status')}  age: {h2.get('age')}")
        if h2.get("cf-cache-status") in ("HIT", "STALE"):
            print("  ✅ 边缘缓存已生效")
        elif h2.get("cf-cache-status") == "MISS":
            print("  ⏳ 可缓存但规则可能还没完全生效，等一分钟重跑 verify")
        else:
            print("  ❌ 仍是 DYNAMIC —— 把上面 diagnose 的输出发回来分析")


def main() -> None:
    stage = sys.argv[1] if len(sys.argv) > 1 else "all"
    token = os.environ.get("CF_TOKEN", "").strip()
    if not token:
        die("请先 export CF_TOKEN=*** （token 不要写进任何文件）")
    zone = get_zone_id(token)
    print(f"zone {ZONE_NAME} → {zone}")
    if stage in ("diagnose", "all"):
        diagnose(token, zone)
    if stage in ("apply", "all"):
        apply_rule(token, zone)
    if stage in ("verify", "all"):
        verify(token, zone)


if __name__ == "__main__":
    main()

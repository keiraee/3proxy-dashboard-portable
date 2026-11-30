import hmac
import csv
import io
import os
import re
import shlex
import sqlite3
import subprocess
import threading
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path
from urllib.parse import quote, urlparse
from zoneinfo import ZoneInfo

from flask import (
    Flask,
    Response,
    abort,
    flash,
    redirect,
    render_template_string,
    request,
    url_for,
)

APP_DIR = Path("/opt/3proxy-dashboard")
DB_PATH = APP_DIR / "dashboard_v3.db"
LOG_PATH = Path("/var/log/3proxy/access.log")
PROXY_CONFIG = Path("/etc/3proxy/3proxy.cfg")
# 自托管字体目录：install-dashboard.sh 会把 assets/fonts 铺到这里
FONT_DIR = APP_DIR / "fonts"

ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "")
CSRF_TOKEN = os.environ.get("CSRF_TOKEN", "")
TZ_NAME = os.environ.get("TZ_NAME", "Asia/Singapore")
TZ = ZoneInfo(TZ_NAME)

app = Flask(__name__)
app.secret_key = CSRF_TOKEN or os.urandom(32)
parse_lock = threading.Lock()

BASE_STYLE = """
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Crect x='3' y='4' width='18' height='6' rx='1.5' fill='none' stroke='%232a78d6' stroke-width='1.75'/%3E%3Crect x='3' y='14' width='18' height='6' rx='1.5' fill='none' stroke='%232a78d6' stroke-width='1.75'/%3E%3C/svg%3E">
<style>
/* 自托管字体，同源加载：面板部署在无外网的机器上，不能依赖 Google Fonts。
   font-display:swap 让文字先用系统字体渲染，字体到位后再替换，小机器首屏不会白等。 */
@font-face{
  font-family:"Inter";font-style:normal;font-weight:400;font-display:swap;
  src:url("__FONT_BASE__/inter-400.woff2") format("woff2");
}
@font-face{
  font-family:"Inter";font-style:normal;font-weight:600;font-display:swap;
  src:url("__FONT_BASE__/inter-600.woff2") format("woff2");
}
@font-face{
  font-family:"JetBrains Mono";font-style:normal;font-weight:400;font-display:swap;
  src:url("__FONT_BASE__/jetbrains-mono-400.woff2") format("woff2");
}
@font-face{
  font-family:"JetBrains Mono";font-style:normal;font-weight:700;font-display:swap;
  src:url("__FONT_BASE__/jetbrains-mono-700.woff2") format("woff2");
}
:root{
  --bg:#ffffff;--surface:#ffffff;--surface-2:#f5f5f4;--surface-3:#e9e9e7;
  --line:#e4e4e1;--text:#111111;--muted:#5c5c59;--faint:#8c8c88;
  --accent:#2a78d6;--bad:#d9463f;--ok:#2f7a4d;
  /* 热度分级（0=空 → 5=最忙），深浅两套主题各一组 */
  --heat-0:#e9e9e7;--heat-1:#d4e4f7;--heat-2:#a8c8ee;--heat-3:#6ea4e0;--heat-4:#2a78d6;--heat-5:#1d5fad;
  --mix-1:#1d5fad;--mix-2:#2a78d6;--mix-3:#4a8fdc;--mix-4:#6ea4e0;--mix-5:#8c8c88;--mix-6:#c5c5c2;
  --radius:6px;
  /* 中文永远排在 webfont 之后：woff2 只含拉丁子集，汉字逐字回退到系统字体
     （Win 微软雅黑 / Mac 苹方 / Linux Noto），不会出现豆腐块。 */
  --font:Inter,-apple-system,"Segoe UI",system-ui,"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;
  --mono:"JetBrains Mono",ui-monospace,"SF Mono",Menlo,Consolas,monospace;
  --shadow:0 8px 24px rgba(17,17,17,.08);
  color-scheme:light;
  font-family:var(--font);font-size:15px;line-height:1.5;
  color:var(--text);background:var(--bg);
}
html[data-theme="dark"]{
  --bg:#111111;--surface:#161616;--surface-2:#1e1e1e;--surface-3:#2a2a2a;
  --line:#2a2a29;--text:#ececea;--muted:#a3a3a0;--faint:#6f6f6c;
  --accent:#3987e5;--bad:#d9463f;--ok:#4caf7d;
  --heat-0:#2a2a2a;--heat-1:#1c3554;--heat-2:#24558a;--heat-3:#2d6cb8;--heat-4:#3987e5;--heat-5:#5aa0f0;
  --mix-1:#3987e5;--mix-2:#5aa0f0;--mix-3:#7ab3f2;--mix-4:#a3c4f0;--mix-5:#6f6f6c;--mix-6:#3a3a38;
  --shadow:0 12px 32px rgba(0,0,0,.45);
  color-scheme:dark;
}
*{box-sizing:border-box}html,body{margin:0;min-height:100vh;background:var(--bg);color:var(--text)}
a{color:inherit}button,input,select{font:inherit;color:inherit}
.mono,.metric .value,.nav-status,th,td.num,.user-name,.daily-row .amt,.hour-col .lbl,.day-col .amt,.day-col .lbl,.kpi .value{font-family:var(--mono);font-variant-numeric:tabular-nums}
.shell{min-height:100vh;display:flex;flex-direction:column}
.topbar{display:flex;align-items:center;justify-content:space-between;gap:16px;height:48px;
  padding:0 20px;background:var(--bg);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:30}
.nav-left,.nav-right{display:flex;align-items:center;gap:14px;min-width:0}
.nav-right{flex-shrink:0}
.brand{font-size:14.5px;font-weight:700;letter-spacing:.02em;white-space:nowrap;text-decoration:none;cursor:pointer}
.brand:hover{opacity:.75}
.nav-status{font-size:13px;color:var(--faint);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
  max-width:min(42vw,520px);font-family:var(--mono)}
.icon-btn{width:28px;height:28px;border:1px solid var(--line);border-radius:4px;background:var(--surface);
  color:var(--muted);cursor:pointer;display:inline-flex;align-items:center;justify-content:center;padding:0}
.icon-btn:hover{background:var(--surface-2);color:var(--text)}
.ico{width:16px;height:16px;display:block;flex-shrink:0}
.btn{border:1px solid var(--line);border-radius:4px;background:var(--surface);color:inherit;
  padding:6px 11px;font-size:14px;cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;gap:6px;line-height:1.3}
.btn:hover{background:var(--surface-2)}
.btn.primary{background:var(--text);color:var(--bg);border-color:var(--text)}
.btn.primary:hover{filter:brightness(1.08)}
.btn.bad{color:var(--bad)}
.btn.ghost{border-color:transparent;background:transparent}
.btn.ghost:hover{background:var(--surface-2)}
.main{flex:1;padding:20px;max-width:1440px;width:100%;margin:0 auto}
/* grid-auto-rows:1fr 让同一行卡片等高；卡片内纵向弹性布局，进度条 margin-top:auto
   顶到底部，副行长短不再影响卡片高度。 */
.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:16px;grid-auto-rows:1fr}
.metric{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:12px 14px;
  display:flex;flex-direction:column}
.metric .label{font-size:13.5px;font-weight:700;display:flex;align-items:center;gap:6px}
.metric .value{font-size:24px;font-weight:700;margin-top:6px;line-height:1.2}
.metric .extra{font-size:13px;color:var(--faint);margin-top:4px}
/* 进度条间距加在前一个元素上：.bar 是 border-box，给自己加 padding-top 会把
   4px 高的条压成内高 0，里面的 i{height:100%} 就画不出来（变成空线）。 */
.metric .extra+.bar{margin-top:auto}
.metric .extra:has(+ .bar){margin-bottom:10px}
.bar{height:4px;flex:none;background:var(--surface-3);border-radius:2px;overflow:hidden;margin-top:10px}
.bar i{display:block;height:100%;background:var(--accent);border-radius:2px}
.section{margin-top:18px}
.section-h{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:0 0 10px}
.section-h h2{margin:0;font-size:14.5px;font-weight:700;display:flex;align-items:center;gap:6px}
.hint{font-size:13px;color:var(--muted);margin:2px 0 0}
.table-wrap{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);overflow:auto}
table{width:100%;border-collapse:collapse}
th,td{padding:10px 12px;text-align:left;border-bottom:1px solid var(--line);font-size:14px;vertical-align:middle}
th{font-size:12.5px;color:var(--faint);font-weight:600;background:var(--surface)}
td.num,th.num{text-align:right}
tr:last-child td{border-bottom:0}
tr:hover td{background:var(--surface-2)}
tr.disabled td{opacity:.55}
.user-name{font-weight:650;text-decoration:none}
.user-name:hover{text-decoration:underline}
.user-note{color:var(--muted);font-size:13px;margin-top:2px}
.status-dot{display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
.status-dot::before{content:"";width:7px;height:7px;border-radius:99px;background:currentColor;display:block}
.status-dot.on{color:var(--accent)}.status-dot.off{color:var(--faint)}.status-dot.ban{color:var(--bad)}
.ops{display:flex;gap:6px;justify-content:flex-end;flex-wrap:wrap}
.ops .btn{padding:4px 9px;font-size:13px}
.ops-cell{text-align:right;white-space:nowrap}
.menu-btn{width:28px;height:28px;border-radius:4px;border:1px solid transparent;background:transparent;
  cursor:pointer;display:inline-flex;align-items:center;justify-content:center;padding:0;color:var(--muted)}
.menu-btn:hover,.menu-btn.open{background:var(--surface-2);border-color:var(--line);color:var(--text)}
.menu{display:none;position:fixed;min-width:172px;background:var(--surface);
  border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:4px;z-index:80;
  max-height:calc(100vh - 16px);overflow:auto}
.menu.open{display:block}
.menu form{display:block;margin:0}
.menu button{display:block;width:100%;text-align:left;border:0;background:transparent;padding:8px 10px;
  border-radius:4px;font:inherit;cursor:pointer;color:var(--text);box-sizing:border-box}
.menu button:hover{background:var(--surface-2)}
.menu button.bad{color:var(--bad)}
.menu .sep{height:1px;background:var(--line);margin:4px}
th.sortable{cursor:pointer;user-select:none;white-space:nowrap}
th.sortable:hover{color:var(--text)}
th.sortable.active{color:var(--text)}
th.sortable.active::after{content:attr(data-dir);margin-left:4px;font-size:10px}
.stack{display:flex;flex-direction:column;gap:8px}
.modal-scrim{display:none;position:fixed;inset:0;background:rgba(17,17,17,.4);z-index:70;align-items:center;justify-content:center;padding:8px}
.modal-scrim.open{display:flex}
html[data-theme="dark"] .modal-scrim{background:rgba(0,0,0,.55)}
.modal{background:var(--surface);border-radius:var(--radius);border:1px solid var(--line);width:min(400px,100%);padding:16px;box-shadow:var(--shadow)}
.modal h3{margin:0 0 6px;font-size:14px}
.modal .hint{margin-bottom:12px}
.modal-actions{display:flex;justify-content:flex-end;gap:8px;margin-top:14px}
.toast{position:fixed;right:16px;bottom:16px;background:var(--text);color:var(--bg);padding:10px 14px;
  border-radius:var(--radius);opacity:0;pointer-events:none;transition:opacity .2s;z-index:100;max-width:320px;font-size:13px}
.toast.show{opacity:1}
.log-box{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);
  padding:10px 12px;font-family:var(--mono);font-size:11.5px;line-height:1.65;
  max-height:340px;overflow:auto;white-space:pre-wrap;word-break:break-all}
.act-list{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);overflow:auto;max-height:420px}
.act-row{display:flex;gap:14px;padding:8px 12px;border-bottom:1px solid var(--line);font-size:12.5px;align-items:baseline}
.act-row:last-child{border-bottom:0}
.act-row:hover{background:var(--surface-2)}
.act-row .t{color:var(--faint);font-family:var(--mono);white-space:nowrap;flex-shrink:0}
.empty{padding:22px 12px;text-align:center;color:var(--faint);background:var(--surface);border:1px solid var(--line);border-radius:var(--radius)}
.flash{margin:0 0 14px;padding:10px 12px;border-radius:var(--radius);font-size:13px;border:1px solid var(--line)}
.flash.success{background:var(--surface);color:var(--ok);border-color:var(--ok)}
.flash.error{background:var(--surface);color:var(--bad);border-color:var(--bad)}
.form-body{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:14px}
.form-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;align-items:end}
.field{display:flex;flex-direction:column;gap:6px;min-width:0}
.field label{font-size:12px;color:var(--faint);font-weight:650}
.input{border:1px solid var(--line);border-radius:4px;padding:8px 10px;width:100%;background:var(--surface);font-family:var(--mono);font-size:13px}
.input:focus{outline:2px solid var(--accent);outline-offset:1px;border-color:var(--accent)}
.btn:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.detail-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.daily-row{display:grid;grid-template-columns:96px minmax(0,1fr) 92px;gap:10px;align-items:center;font-size:12px;padding:4px 0}
.daily-row .amt{text-align:right}
.bar-track{height:4px;background:var(--surface-3);border-radius:2px;overflow:hidden}
.bar-track i{display:block;height:100%;background:var(--accent);border-radius:2px}
.day-cols{display:flex;align-items:stretch;gap:4px;height:180px}
.day-col{flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;min-width:0}
.day-col .amt{font-size:11px;color:var(--faint);font-family:var(--mono);margin:0 0 4px;white-space:nowrap;opacity:0}
.day-col:hover .amt{opacity:1}
.day-col .stack-bar{display:flex;flex-direction:column;justify-content:flex-end;width:100%;min-height:3px;border-radius:2px 2px 0 0;overflow:hidden}
.day-col .stack-bar i{display:block;width:100%;min-height:0}
.day-col .stack-bar .up{background:var(--muted)}
.day-col .stack-bar .down{background:var(--accent)}
.day-col .lbl{font-size:11px;color:var(--faint);font-family:var(--mono);white-space:nowrap;margin-top:5px}
.hour-cols{display:flex;align-items:flex-end;gap:4px;height:150px}
.hour-col{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;min-width:0;height:100%}
.hour-col .bar{display:block;width:100%;border-radius:2px 2px 0 0;min-height:3px;background:var(--accent)}
.hour-col.peak .bar{background:var(--bad)}
.hour-col .lbl{font-size:11px;color:var(--faint);font-family:var(--mono);margin-top:5px}
.updown-legend{display:flex;gap:12px;font-size:12px;color:var(--muted);font-family:var(--mono)}
.updown-legend i{width:8px;height:8px;border-radius:2px;display:inline-block;margin-right:4px}
.updown-legend .up i{background:var(--muted)}
.updown-legend .down i{background:var(--accent)}
.dest-wrap{overflow:auto;border:1px solid var(--line);border-radius:var(--radius);background:var(--surface)}
.dest-table{width:100%;border-collapse:collapse;font-size:12px}
.dest-table th,.dest-table td{padding:8px 10px;border-bottom:1px solid var(--line);text-align:left}
.dest-table th{font-size:11px;color:var(--faint);font-weight:600}
.dest-table td.num,.dest-table th.num{text-align:right;font-family:var(--mono);font-variant-numeric:tabular-nums}
.dest-table tr:last-child td{border-bottom:0}
.dest-table tr:hover td{background:var(--surface-2)}
.dest-host{font-weight:650;word-break:break-all}
.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:16px;grid-auto-rows:1fr}
.bar-btn{height:10px;border-radius:2px;overflow:hidden;display:flex}
.bar-btn i{display:block;height:100%}
.footer{margin-top:18px;font-size:13px;color:var(--faint)}
svg.sprite{position:absolute;overflow:hidden;width:0;height:0}

/* ---------- 分析台布局 ---------- */
.tile{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:12px 14px}
.chart-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:0 0 12px}
.chart-grid .span-2{grid-column:span 2}
.tile-h{display:flex;align-items:baseline;justify-content:space-between;gap:8px;margin-bottom:10px}
.tile-h h3{margin:0;font-size:13.5px;font-weight:700}
.tile-h .hint{margin:0}
/* 时段热力：7 天 × 24 小时，格子按流量深浅着色 */
.heat-wrap{overflow:auto}
.heat{display:grid;grid-template-columns:72px repeat(24,minmax(18px,1fr));gap:3px;align-items:center;min-width:780px}
.heat .h,.heat .d{font-size:11px;color:var(--faint);font-family:var(--mono)}
.heat .h{text-align:center}
/* 热力分 5 档，用 CSS 变量而不是内联颜色 —— 切深色主题时颜色自动跟着换，
   不用为了主题再渲染一遍页面（内联 fill 拿不到 var() 以外的主题信息）。 */
.heat-cell{display:block;height:18px;border-radius:2px;background:var(--heat-0)}
.heat-cell.l1{background:var(--heat-1)}
.heat-cell.l2{background:var(--heat-2)}
.heat-cell.l3{background:var(--heat-3)}
.heat-cell.l4{background:var(--heat-4)}
.heat-cell.l5{background:var(--heat-5)}
.heat-cell.peak{outline:1px solid var(--bad)}
.heat-cell.now{box-shadow:inset 0 0 0 1px var(--text)}
.heat-legend{display:flex;align-items:center;gap:6px;margin-top:10px;font-size:13px;color:var(--faint)}
.heat-legend b{width:14px;height:8px;border-radius:2px;display:block}
.heat-swatch.l1{background:var(--heat-1)}.heat-swatch.l2{background:var(--heat-2)}
.heat-swatch.l3{background:var(--heat-3)}.heat-swatch.l4{background:var(--heat-4)}
.heat-swatch.l5{background:var(--heat-5)}
.mix-swatch.s1{background:var(--mix-1)}.mix-swatch.s2{background:var(--mix-2)}
.mix-swatch.s3{background:var(--mix-3)}.mix-swatch.s4{background:var(--mix-4)}
.mix-swatch.s5{background:var(--mix-5)}.mix-swatch.s6{background:var(--mix-6)}
/* 作息曲线 / 按日用量 */
.hour-profile{display:flex;align-items:flex-end;gap:4px;height:170px}
.hour-profile.empty{display:flex;align-items:center;justify-content:center}
.hour-col{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;min-width:0;height:100%}
.hour-col .bar{display:block;width:100%;border-radius:2px 2px 0 0;min-height:3px;background:var(--accent)}
.hour-col.peak .bar{background:var(--bad)}
.hour-col .lbl{font-size:11px;color:var(--faint);font-family:var(--mono);margin-top:6px}
.day-cols.compact{height:170px;gap:10px}
.day-cols.compact .day-col .amt{opacity:1;font-size:11px;color:var(--text);margin-bottom:6px}
.day-cols.compact .day-col .lbl{margin-top:4px}
/* 趋势图 */
.trend-svg{width:100%;height:auto;aspect-ratio:1100/320;display:block}
.trend-note{font-size:13px;color:var(--muted);margin:6px 0 0}
/* 上下行结构条 */
.updown{display:flex;height:4px;border-radius:2px;overflow:hidden;font-size:0;margin-top:12px}
.updown i{display:block;min-width:0;height:100%}
.updown .up{background:var(--muted)}
.updown .down{background:var(--accent)}
/* 站点构成环图 + 图例 */
.traffic-mix{display:grid;grid-template-columns:170px minmax(0,1fr);gap:16px;align-items:center}
.traffic-mix.hide{display:none}
.mix-svg{width:170px;height:170px;display:block}
.mix-legend{display:flex;flex-direction:column;gap:6px;font-size:13px}
.mix-legend span{display:flex;align-items:center;gap:8px;width:100%;min-width:0}
.mix-legend i{width:8px;height:8px;border-radius:99px;display:block;flex-shrink:0}
.mix-legend b{font-weight:650;word-break:break-all;min-width:0;flex:1}
.mix-legend em{font-style:normal;color:var(--faint);margin-left:auto;white-space:nowrap;font-family:var(--mono)}
/* 站点排行条 */
.site-bars{display:flex;flex-direction:column;gap:8px;margin:0}
.site-bar-row{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(0,2.2fr) auto;gap:10px;align-items:center;font-size:13px}
.site-bar-row .track{height:4px;background:var(--surface-3);border-radius:2px;overflow:hidden}
.site-bar-row .fill{display:block;height:100%;border-radius:2px;background:var(--accent)}
/* 客户端卡片 */
.client-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:8px;margin-top:10px}
.client-card{padding:10px 12px;border:1px solid var(--line);border-radius:var(--radius);background:var(--surface-2)}
.client-card .ip{font-weight:700;font-size:13px;font-family:var(--mono)}
.client-card.on{border-color:var(--accent)}
.client-card.on .ip{color:var(--accent)}
.client-card .meta{font-size:13px;color:var(--faint);margin-top:4px}
/* 工作日 / 周末对比 */
.week-split{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px}
.week-card{padding:12px 14px;border:1px solid var(--line);border-radius:var(--radius);background:var(--surface)}
.week-card .label{font-size:13px;color:var(--muted)}
.week-card .value{font-size:20px;font-weight:700;margin:6px 0;font-family:var(--mono)}
.week-card .track{height:4px;background:var(--surface-3);border-radius:2px;overflow:hidden}
.week-card .fill{display:block;height:100%;border-radius:2px;background:var(--accent)}
/* 分析台的两栏 / 三栏区块 */
.traffic-board{display:grid;grid-template-columns:minmax(0,1.45fr) minmax(0,1fr);gap:12px;margin:0 0 12px}
.traffic-insights{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:0 0 12px}
.traffic-stat .label{font-size:13px;font-weight:700}
.traffic-stat .value{font-size:20px;font-weight:700;margin:6px 0 4px;font-family:var(--mono)}
.traffic-stat .track{height:4px;background:var(--surface-3);border-radius:2px;overflow:hidden;margin-top:8px}
.traffic-stat .fill{display:block;height:100%;border-radius:2px;background:var(--accent)}
.traffic-tables{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.15fr);gap:12px;margin-top:12px}
.traffic-tables .dest-wrap{max-height:min(46vh,460px)}
.traffic-summary{margin:0 0 12px;padding:10px 12px;border-radius:var(--radius);background:var(--surface-2);border:1px solid var(--line);font-size:13px}
.chart-empty{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;height:120px;color:var(--faint);font-size:13px}
.chart-empty .ico{width:20px;height:20px;opacity:.75}
.egress-line{font-size:13px}
.egress-line+.egress-line{margin-top:6px}

@media(max-width:1100px){.metrics{grid-template-columns:repeat(2,1fr)}.chart-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:900px){.nav-status{display:none}.detail-grid{grid-template-columns:1fr}
  .traffic-insights,.traffic-board,.traffic-tables{grid-template-columns:1fr}}
@media(max-width:720px){.form-grid{grid-template-columns:1fr}}
@media(max-width:560px){.metrics{grid-template-columns:1fr}.main{padding:14px}.topbar{padding:0 12px}
  .chart-grid{grid-template-columns:1fr}.chart-grid .span-2{grid-column:auto}.kpis{grid-template-columns:1fr}}
</style>
<script>
try{var t=localStorage.getItem("3p-panel-theme");
if(t==="dark"||t==="light"){document.documentElement.setAttribute("data-theme",t);}
else if(window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches){document.documentElement.setAttribute("data-theme","dark");}}catch(e){}
function toggleTheme(){
  var next=document.documentElement.getAttribute("data-theme")==="dark"?"light":"dark";
  document.documentElement.setAttribute("data-theme",next);
  try{localStorage.setItem("3p-panel-theme",next)}catch(e){}
  var u=document.querySelector("#themeBtn use");
  if(u){u.setAttribute("href",next==="dark"?"#i-sun":"#i-moon");}
}
document.addEventListener("submit",function(e){
  if(e.defaultPrevented)return; // 用户取消确认框时不要置灰按钮,否则会一直卡在"处理中…"
  var b=e.target.querySelector("button[type=submit]");
  if(b&&!b.disabled){b.dataset.label=b.textContent;b.disabled=true;b.textContent="处理中…";}
});
function sortUsers(th){
  var table=document.getElementById("userTable");
  if(!table)return;
  var idx=Array.prototype.indexOf.call(th.parentNode.children,th);
  var dir=th.dataset.sortdir==="asc"?-1:1;
  Array.prototype.forEach.call(th.parentNode.children,function(h){h.classList.remove("active");h.removeAttribute("data-dir");h.removeAttribute("data-sortdir");});
  th.classList.add("active");
  th.dataset.sortdir=dir===1?"asc":"desc";
  th.setAttribute("data-dir",dir===1?"↑":"↓");
  var rows=Array.prototype.slice.call(table.tBodies[0].rows);
  rows.sort(function(a,b){
    var ca=a.cells[idx],cb=b.cells[idx];
    var va=ca.dataset.v,vb=cb.dataset.v;
    if(va!==undefined&&vb!==undefined){return (parseFloat(va)-parseFloat(vb))*dir;}
    var sa=(ca.dataset.s!==undefined?ca.dataset.s:ca.textContent).trim();
    var sb=(cb.dataset.s!==undefined?cb.dataset.s:cb.textContent).trim();
    return (sa<sb?-1:sa>sb?1:0)*dir;
  });
  rows.forEach(function(r){table.tBodies[0].appendChild(r);});
}
function openModal(id){
  var m=document.getElementById(id||"addModal");
  if(!m)return;
  m.classList.add("open");
  var f=m.querySelector("input");
  if(f)f.focus();
}
function closeModal(m){
  var s=(m&&m.classList&&m.classList.contains("modal-scrim"))?m:document.querySelector(".modal-scrim.open");
  if(s)s.classList.remove("open");
}
document.addEventListener("keydown",function(e){
  if(e.key==="Escape"){
    var s=document.querySelector(".modal-scrim.open");
    if(s)s.classList.remove("open");
    closeMenus();
  }
});
function toast(msg){
  var t=document.getElementById("toast");
  if(!t){t=document.createElement("div");t.id="toast";t.className="toast";document.body.appendChild(t);}
  t.textContent=msg;t.classList.add("show");
  clearTimeout(t._h);t._h=setTimeout(function(){t.classList.remove("show");},1800);
}
function copyText(text,msg){
  if(navigator.clipboard&&navigator.clipboard.writeText){
    navigator.clipboard.writeText(text).then(function(){toast(msg||"已复制");},function(){fallbackCopy(text,msg);});
  }else{fallbackCopy(text,msg);}
}
function fallbackCopy(text,msg){
  var ta=document.createElement("textarea");
  ta.value=text;ta.style.position="fixed";ta.style.opacity="0";
  document.body.appendChild(ta);ta.select();
  try{document.execCommand("copy");toast(msg||"已复制");}catch(e){toast("复制失败");}
  document.body.removeChild(ta);
}
function copyProxy(name,scheme){
  scheme=scheme||"socks5";
  var url="/users/"+encodeURIComponent(name)+"/proxy"+(scheme==="http"?"?scheme=http":"");
  fetch(url,{credentials:"same-origin"})
    .then(function(r){if(!r.ok)throw new Error("bad");return r.text();})
    .then(function(t){copyText(t,scheme==="http"?"已复制 HTTP 代理连接":"已复制 SOCKS5 代理连接");})
    .catch(function(){toast("获取代理连接失败");});
}
function copyPassword(name){
  fetch("/users/"+encodeURIComponent(name)+"/password",{credentials:"same-origin"})
    .then(function(r){if(!r.ok)throw new Error("bad");return r.text();})
    .then(function(t){copyText(t,"已复制密码");})
    .catch(function(){toast("获取密码失败");});
}
function closeMenus(){
  Array.prototype.forEach.call(document.querySelectorAll(".menu.open"),function(m){m.classList.remove("open");});
  Array.prototype.forEach.call(document.querySelectorAll(".menu-btn.open"),function(b){b.classList.remove("open");});
}
function toggleMenu(btn,ev){
  if(ev&&ev.stopPropagation){ev.stopPropagation();}
  var menu=btn.nextElementSibling;
  if(!menu)return;
  var wasOpen=menu.classList.contains("open");
  closeMenus();
  if(wasOpen)return;
  menu.classList.add("open");
  btn.classList.add("open");
  var r=btn.getBoundingClientRect();
  var top=r.bottom+4;
  if(top+menu.offsetHeight>window.innerHeight-8){top=Math.max(8,r.top-4-menu.offsetHeight);}
  menu.style.top=top+"px";
  menu.style.left=Math.max(8,Math.min(r.right-menu.offsetWidth,window.innerWidth-menu.offsetWidth-8))+"px";
}
document.addEventListener("click",function(e){
  if(!e.target.closest||(!e.target.closest(".menu")&&!e.target.closest(".menu-btn"))){closeMenus();}
});
window.addEventListener("scroll",closeMenus,true);
</script>
"""

HEADER = """
<svg class="sprite" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
  <symbol id="i-sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></symbol>
  <symbol id="i-moon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9z"/></symbol>
  <symbol id="i-users" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="3"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/></symbol>
  <symbol id="i-more" viewBox="0 0 24 24" fill="currentColor"><circle cx="12" cy="6" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="12" cy="18" r="1.6"/></symbol>
  <symbol id="i-activity" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round"><path d="M22 12h-4l-3 7L9 5l-3 7H2"/></symbol>
  <symbol id="i-chart" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round"><path d="M18 20V10M12 20V4M6 20v-6"/></symbol>
  <symbol id="i-server" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round"><rect x="3" y="4" width="18" height="6" rx="1.5"/><rect x="3" y="14" width="18" height="6" rx="1.5"/><path d="M7 7h.01M7 17h.01"/></symbol>
</svg>
<header class="topbar">
  <div class="nav-left">
    <a class="brand" href="{{ url_for('index') }}">3proxy Panel</a>
  </div>
  <div class="nav-right">
    <div class="nav-status">{{ proxy_badge }} · 时区 {{ timezone }}</div>
    <button id="themeBtn" class="icon-btn" type="button" aria-label="切换主题" title="主题" onclick="toggleTheme()">
      <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-moon"/></svg>
    </button>
    <button class="btn" type="button" onclick="toggleMenu(this,event)">菜单</button>
    <div class="menu">
      <button type="button" onclick="location.href='{{ url_for('logs_page') }}'">系统日志总览</button>
      <div class="sep"></div>
      <button type="button" onclick="location.href='{{ url_for('logs_download', h=1) }}'">下载连接日志 · 最近 1 小时</button>
      <button type="button" onclick="location.href='{{ url_for('logs_download', h=24) }}'">下载连接日志 · 最近 24 小时</button>
      <button type="button" onclick="location.href='{{ url_for('logs_download', h=72) }}'">下载连接日志 · 最近 3 天</button>
      <button type="button" onclick="location.href='{{ url_for('logs_download') }}'">下载连接日志 · 全部</button>
    </div>
  </div>
</header>
"""


def local_day(ts):
    # 把 Unix 时间戳按面板配置的时区 TZ_NAME 折算成 YYYY-MM-DD。
    # 不能依赖 SQLite 的 'localtime'：它用的是服务器系统时区（/etc/localtime 或 TZ 环境变量），
    # 与面板配置的 TZ_NAME 不一致时，趋势图/24 小时分布会整体偏移。
    if ts is None:
        return None
    return datetime.fromtimestamp(int(ts), TZ).strftime("%Y-%m-%d")


def local_hour(ts):
    # 同上，折算成 00-23 的小时字符串，供 24 小时分布使用。
    if ts is None:
        return None
    return datetime.fromtimestamp(int(ts), TZ).strftime("%H")


def local_hour_key(ts):
    """把时间戳折算成「本地整点」的 epoch 秒，供按小时分桶/排序。

    直接用 SQLite 的 strftime('%s', datetime(ts,'unixepoch','localtime'))
    会返回 NULL（时区转换后的字符串不是 %s 能解析的形式），
    而且 GROUP BY 里 NULL 会全被当成一组，图就静默空掉了。
    """
    if ts is None:
        return None
    moment = datetime.fromtimestamp(int(ts), TZ).replace(
        minute=0, second=0, microsecond=0
    )
    return int(moment.timestamp())


def local_weekday(ts):
    # 0=周日 … 6=周六，按 TZ_NAME 折算，供工作日/周末对比使用。
    if ts is None:
        return None
    # Python 的 weekday() 是 0=周一，先 +1 再对 7 取模换成 0=周日
    return (datetime.fromtimestamp(int(ts), TZ).weekday() + 1) % 7


def db_connection():
    connection = sqlite3.connect(DB_PATH, timeout=20)
    connection.row_factory = sqlite3.Row
    # 注册按 TZ_NAME 分桶的函数，替代受系统时区影响的 'localtime'
    connection.create_function("local_day", 1, local_day, deterministic=True)
    connection.create_function("local_hour", 1, local_hour, deterministic=True)
    connection.create_function("local_weekday", 1, local_weekday, deterministic=True)
    connection.create_function("local_hour_key", 1, local_hour_key, deterministic=True)
    return connection


def init_db():
    APP_DIR.mkdir(parents=True, exist_ok=True)

    with db_connection() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY,
                password TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS traffic (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_key TEXT NOT NULL UNIQUE,
                ts INTEGER NOT NULL,
                username TEXT NOT NULL,
                client_ip TEXT NOT NULL,
                target TEXT NOT NULL,
                download INTEGER NOT NULL DEFAULT 0,
                upload INTEGER NOT NULL DEFAULT 0,
                host TEXT
            )
            """
        )
        # 旧库迁移：补 host 列（目标域名，来自日志 H:%n）
        try:
            conn.execute("ALTER TABLE traffic ADD COLUMN host TEXT")
        except sqlite3.OperationalError:
            pass
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_traffic_user_ts "
            "ON traffic(username, ts)"
        )


def get_state(conn, key, default=""):
    row = conn.execute(
        "SELECT value FROM state WHERE key = ?", (key,)
    ).fetchone()
    return row["value"] if row else default


def set_state(conn, key, value):
    conn.execute(
        """
        INSERT INTO state(key, value) VALUES(?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, str(value)),
    )


def import_users_from_config():
    if not PROXY_CONFIG.exists():
        return

    try:
        lines = PROXY_CONFIG.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return

    imported = []

    for line in lines:
        stripped = line.strip()

        if not stripped or stripped.startswith("#"):
            continue

        try:
            parts = shlex.split(stripped)
        except ValueError:
            continue

        if not parts or parts[0] != "users":
            continue

        for token in parts[1:]:
            segments = token.split(":", 2)

            if len(segments) != 3 or segments[1].upper() != "CL":
                continue

            username, _, password = segments

            if username.startswith("__"):
                continue

            imported.append((username, password))

    now = int(datetime.now(TZ).timestamp())

    with db_connection() as conn:
        for username, password in imported:
            conn.execute(
                """
                INSERT OR IGNORE INTO users(username, password, enabled, created_at)
                VALUES(?, ?, 1, ?)
                """,
                (username, password, now),
            )


def upgrade_logformat():
    # 旧配置迁移：logformat 补 H:%n（目标域名）/ D:%D（时长）/ E:%E（结果码）
    # 只改配置文件，3proxy 重启后生效（不在此处重启，避免面板崩溃循环牵动代理）
    if not PROXY_CONFIG.exists():
        return

    try:
        lines = PROXY_CONFIG.read_text(
            encoding="utf-8", errors="ignore"
        ).splitlines()
    except OSError:
        return

    if any("H:%n" in line for line in lines):
        return

    new_line = (
        'logformat "-L%t %U %C:%c %R:%r IN:%I OUT:%O H:%n D:%D E:%E"'
    )

    for index, line in enumerate(lines):
        if line.strip().startswith("logformat "):
            lines[index] = new_line
            break
    else:
        return

    try:
        PROXY_CONFIG.write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )
    except OSError:
        pass


def split_endpoint(endpoint):
    if ":" not in endpoint:
        return endpoint

    host, port = endpoint.rsplit(":", 1)

    if port.isdigit():
        return host

    return endpoint


def parse_log_incrementally():
    if not LOG_PATH.exists():
        return

    with parse_lock:
        try:
            stat = LOG_PATH.stat()
        except OSError:
            return

        inode = f"{stat.st_dev}:{stat.st_ino}"

        with db_connection() as conn:
            old_inode = get_state(conn, "log_inode")
            old_offset = int(get_state(conn, "log_offset", "0") or 0)
            generation = int(get_state(conn, "log_generation", "0") or 0)

            if old_inode != inode or stat.st_size < old_offset:
                old_offset = 0
                # 截断(如 copytruncate)/换文件后偏移量从头再来,
                # event_key 递增代数,避免与旧记录同键碰撞被 INSERT OR IGNORE 静默丢弃
                generation += 1

            with LOG_PATH.open("rb") as log_file:
                log_file.seek(old_offset)
                # 只有完整读到换行结尾的行,才把偏移量推进到该行之后;
                # 半行(3proxy 尚未写完)不推进,留待下次补全后再解析
                safe_offset = old_offset

                while True:
                    line_offset = log_file.tell()
                    raw_line = log_file.readline()

                    if not raw_line:
                        break

                    # 3proxy 仍在写入的半行(无换行结尾)留待下次解析,避免被截断入库
                    if not raw_line.endswith(b"\n"):
                        break

                    # 这一行已完整读取,偏移量可安全推进(格式不匹配也可永久跳过)
                    safe_offset = log_file.tell()

                    line = raw_line.decode("utf-8", errors="ignore").strip()

                    match = re.search(
                        r"^L(\d+)\s+(\S+)\s+(\S+)\s+(\S+).*?"
                        r"IN:(\d+)\s+OUT:(\d+)"
                        r"(?:\s+H:(\S+))?(?:\s+D:(\d+))?(?:\s+E:(\d+))?",
                        line,
                    )

                    if not match:
                        continue

                    ts = int(match.group(1))
                    username = match.group(2)

                    if username == "-":
                        continue

                    client_ip = split_endpoint(match.group(3))
                    target = match.group(4)
                    download = int(match.group(5))
                    upload = int(match.group(6))
                    host = (match.group(7) or "").strip("[]")
                    event_key = f"{inode}:{generation}:{line_offset}"

                    conn.execute(
                        """
                        INSERT OR IGNORE INTO traffic(
                            event_key, ts, username, client_ip,
                            target, download, upload, host
                        )
                        VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            event_key,
                            ts,
                            username,
                            client_ip,
                            target,
                            download,
                            upload,
                            host,
                        ),
                    )

                set_state(conn, "log_inode", inode)
                set_state(conn, "log_offset", safe_offset)
                set_state(conn, "log_generation", generation)


def authorized():
    auth = request.authorization

    # ADMIN_PASS 未配置(为空)时必须拒绝,否则空密码会通过比较直接登录
    if not ADMIN_PASS or not auth:
        return False

    return (
        hmac.compare_digest(auth.username or "", ADMIN_USER)
        and hmac.compare_digest(auth.password or "", ADMIN_PASS)
    )


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not authorized():
            return Response(
                "需要管理员身份验证",
                401,
                {"WWW-Authenticate": 'Basic realm="3proxy Dashboard"'},
            )

        return view(*args, **kwargs)

    return wrapped


def base_style():
    """把字体站内地址注入样式表。

    用 url_for 而不是写死 "/fonts"：面板万一被挂到子路径下，相对根路径会 404，
    字体就会静默回退系统字体（不报错、只是变丑，很难发现）。
    """
    return BASE_STYLE.replace(
        "__FONT_BASE__", url_for("font_file", name="")[:-1]
    )


@app.route("/fonts/<name>")
def font_file(name):
    """自托管字体分发自托管字体目录。

    字体是纯静态资源，但刻意不加 @login_required：部分浏览器在带 Basic Auth
    的页面上请求字体时会丢掉凭据，导致 401 → 静默回退系统字体（看起来像字体没生效）。
    字体本身不含任何敏感信息，放开无风险。
    """
    allowed = {
        "inter-400.woff2",
        "inter-600.woff2",
        "jetbrains-mono-400.woff2",
        "jetbrains-mono-700.woff2",
    }
    if name not in allowed:
        abort(404)

    path = FONT_DIR / name
    if not path.is_file():
        abort(404)

    response = Response(path.read_bytes(), mimetype="font/woff2")
    # 字体内容随发版变化，但同一个 version 内不会变；短缓存 + 强校验足够
    response.headers["Cache-Control"] = "public, max-age=604800"
    return response


def validate_csrf():
    token = request.form.get("csrf_token", "")

    # CSRF_TOKEN 为空时必须拒绝,否则空 token 会通过比较
    if not CSRF_TOKEN or not hmac.compare_digest(token, CSRF_TOKEN):
        abort(403)


def format_bytes(value):
    value = int(value or 0)
    units = ["B", "KB", "MB", "GB", "TB"]
    amount = float(value)

    for unit in units:
        if amount < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(amount)} {unit}"

            return f"{amount:.2f} {unit}".replace(".00 ", " ")

        amount /= 1024

    return f"{value} B"


app.jinja_env.filters["bytes"] = format_bytes


def time_boundaries():
    now = datetime.now(TZ)
    day_start = int(
        now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    )
    month_start = int(
        now.replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        ).timestamp()
    )

    return now, day_start, month_start


def restart_3proxy():
    result = subprocess.run(
        ["systemctl", "restart", "3proxy"],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(message or "无法重启 3proxy")


def rebuild_users_config():
    if not PROXY_CONFIG.exists():
        raise RuntimeError("未找到 3proxy 配置文件")

    with db_connection() as conn:
        active_users = conn.execute(
            """
            SELECT username, password
            FROM users
            WHERE enabled = 1
            ORDER BY username
            """
        ).fetchall()

    original = PROXY_CONFIG.read_text(
        encoding="utf-8", errors="ignore"
    ).splitlines()

    backup = PROXY_CONFIG.with_suffix(".cfg.dashboard.bak")
    backup.write_text("\n".join(original) + "\n", encoding="utf-8")

    filtered = []
    inserted = False

    if active_users:
        credentials = " ".join(
            f"{row['username']}:CL:{row['password']}"
            for row in active_users
        )
    else:
        placeholder = os.urandom(24).hex()
        credentials = f"__no_active_users__:CL:{placeholder}"

    users_line = f"users {credentials}"

    for line in original:
        stripped = line.strip()

        if stripped.startswith("users "):
            continue

        if not inserted and stripped.startswith("socks "):
            filtered.append(users_line)
            filtered.append("")
            inserted = True

        filtered.append(line)

    if not inserted:
        filtered.append("")
        filtered.append(users_line)

    PROXY_CONFIG.write_text(
        "\n".join(filtered).rstrip() + "\n",
        encoding="utf-8",
    )

    try:
        restart_3proxy()
    except Exception:
        PROXY_CONFIG.write_text(
            backup.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        restart_3proxy()
        raise


def dashboard_rows():
    now, day_start, month_start = time_boundaries()
    now_ts = int(now.timestamp())
    online_cutoff = now_ts - 180
    recent_ip_cutoff = now_ts - 86400

    with db_connection() as conn:
        users = conn.execute(
            "SELECT * FROM users ORDER BY username"
        ).fetchall()

        output = []

        for user in users:
            totals = conn.execute(
                """
                SELECT
                    COALESCE(SUM(
                        CASE WHEN ts >= ? THEN download + upload ELSE 0 END
                    ), 0) AS today_total,
                    COALESCE(SUM(
                        CASE WHEN ts >= ? THEN download + upload ELSE 0 END
                    ), 0) AS month_total,
                    COALESCE(SUM(download), 0) AS total_download,
                    COALESCE(SUM(upload), 0) AS total_upload,
                    COALESCE(MAX(ts), 0) AS last_seen
                FROM traffic
                WHERE username = ?
                """,
                (day_start, month_start, user["username"]),
            ).fetchone()

            last = conn.execute(
                """
                SELECT client_ip, target
                FROM traffic
                WHERE username = ?
                ORDER BY ts DESC
                LIMIT 1
                """,
                (user["username"],),
            ).fetchone()

            ip_count = conn.execute(
                """
                SELECT COUNT(DISTINCT client_ip) AS count
                FROM traffic
                WHERE username = ? AND ts >= ?
                """,
                (user["username"], recent_ip_cutoff),
            ).fetchone()["count"]

            output.append(
                {
                    "username": user["username"],
                    "enabled": bool(user["enabled"]),
                    "today_total": totals["today_total"],
                    "month_total": totals["month_total"],
                    "total_download": totals["total_download"],
                    "total_upload": totals["total_upload"],
                    "last_seen": totals["last_seen"],
                    "last_ip": last["client_ip"] if last else "—",
                    "last_target": last["target"] if last else "—",
                    "ip_count": ip_count,
                    "online": (
                        bool(user["enabled"])
                        and totals["last_seen"] >= online_cutoff
                    ),
                }
            )

    return output


def redirect_back(fallback="index"):
    # 操作后回到来源页（仅允许站内路径，防开放重定向）
    target = request.form.get("next") or request.referrer or ""
    path = urlparse(target).path
    # 浏览器会把 \ 当作 /,因此 "/\evil.com" 同样会跳转到外站
    if (
        path.startswith("/")
        and not path.startswith("//")
        and "\\" not in path
        and not any(ord(char) < 32 for char in path)
    ):
        return redirect(path)
    return redirect(url_for(fallback))


@app.route("/")
@login_required
def index():
    parse_log_incrementally()
    rows = dashboard_rows()
    # 复制 IP 用：取主机名（IPv6 不带方括号，便于粘到客户端服务器栏）
    proxy_host = urlparse("//" + request.host).hostname or request.host

    total_today = sum(row["today_total"] for row in rows)
    total_month = sum(row["month_total"] for row in rows)
    online_count = sum(1 for row in rows if row["online"])

    # 卡片里的进度条都是「相对参照」，不是配额。
    user_total = len(rows)
    enabled_total = sum(1 for row in rows if row["enabled"])
    user_bar = round(enabled_total / user_total * 100) if user_total else 0
    online_bar = round(online_count / user_total * 100) if user_total else 0
    today_bar = round(total_today / total_month * 100) if total_month else 0
    # 本月流量条的参照是「本月已过时间」：只在月中有意义，
    # 写死 100% 就是纯装饰，看不出「这个月还剩多久」。
    now_local = datetime.now(TZ)
    days_in_month = (
        (now_local.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    ).day
    month_day = now_local.day
    month_days = days_in_month
    month_bar = round(month_day / days_in_month * 100) if total_month else 0

    template = """
<!doctype html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>3proxy 管理面板</title>
""" + base_style() + """
</head>
<body>
<div class="shell">
""" + HEADER + """
<main class="main">
{% with messages = get_flashed_messages(with_categories=true) %}
    {% for category, message in messages %}
        <div class="flash {{ category }}">{{ message }}</div>
    {% endfor %}
{% endwith %}

<div class="metrics">
    <div class="metric">
        <div class="label"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-users"/></svg>用户总数</div>
        <div class="value">{{ rows|length }}</div>
        <div class="extra">已启用 {{ enabled_count }} · 在线 {{ online_count }}</div>
        <div class="bar"><i style="width:{{ user_bar }}%"></i></div>
    </div>
    <div class="metric">
        <div class="label"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-activity"/></svg>当前在线</div>
        <div class="value">{{ online_count }}</div>
        <div class="extra">最近 3 分钟有活动</div>
        <div class="bar"><i style="width:{{ online_bar }}%"></i></div>
    </div>
    <div class="metric">
        <div class="label"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-chart"/></svg>今日流量</div>
        <div class="value">{{ total_today|bytes }}</div>
        <div class="extra">下载 + 上传合计</div>
        <div class="bar"><i style="width:{{ today_bar }}%"></i></div>
    </div>
    <div class="metric">
        <div class="label"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-server"/></svg>本月流量</div>
        <div class="value">{{ total_month|bytes }}</div>
        <div class="extra">时间进度 {{ month_bar }}%（{{ month_day }}/{{ month_days }} 日） · {{ timezone }}</div>
        <div class="bar"><i style="width:{{ month_bar }}%"></i></div>
    </div>
</div>

<section class="section">
    <div class="section-h">
        <div>
            <h2><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-users"/></svg>用户列表</h2>
            <p class="hint">在线状态根据最近 3 分钟内的连接活动判断；点击用户名查看流量分析。当前端口：SOCKS5 {{ socks_port_value }}{% if http_port %} · HTTP {{ http_port }}{% endif %}</p>
        </div>
        <div class="ops-bar">
            <button class="btn" type="button" data-ip="{{ proxy_host|e }}" onclick="copyText(this.dataset.ip,'已复制 IP')">复制 IP</button>
            <button class="btn primary" type="button" onclick="openModal('addModal')">+ 新增用户</button>
        </div>
    </div>
    {% if rows %}
    <div class="table-wrap">
        <table id="userTable">
            <thead>
            <tr>
                <th class="sortable" onclick="sortUsers(this)">用户</th>
                <th>状态</th>
                <th class="num sortable" onclick="sortUsers(this)">今日</th>
                <th class="num sortable" onclick="sortUsers(this)">本月</th>
                <th class="num sortable" onclick="sortUsers(this)">累计下载 / 上传</th>
                <th>最近 IP</th>
                <th class="num sortable" onclick="sortUsers(this)" title="近 24 小时内出现过的不同客户端 IP 数">24h IP ⓘ</th>
                <th class="num">操作</th>
            </tr>
            </thead>
            <tbody>
            {% for row in rows %}
            <tr class="{{ 'disabled' if not row.enabled else '' }}" data-name="{{ row.username }}">
                <td data-s="{{ row.username }}">
                    <a class="user-name" href="{{ url_for('user_detail', username=row.username) }}">{{ row.username }}</a>
                    <div class="user-note" title="最近目标 · {{ row.last_target }}">最近目标 · {{ row.last_target }}</div>
                </td>
                <td>
                    {% if not row.enabled %}
                        <span class="status-dot ban">已禁用</span>
                    {% elif row.online %}
                        <span class="status-dot on">在线</span>
                    {% else %}
                        <span class="status-dot off">离线</span>
                    {% endif %}
                </td>
                <td class="num" data-v="{{ row.today_total }}">{{ row.today_total|bytes }}</td>
                <td class="num" data-v="{{ row.month_total }}">{{ row.month_total|bytes }}</td>
                <td class="num" data-v="{{ row.total_download + row.total_upload }}">
                    ↓ {{ row.total_download|bytes }}
                    <div class="user-note">↑ {{ row.total_upload|bytes }}</div>
                </td>
                <td class="mono">{{ row.last_ip }}</td>
                <td class="num" data-v="{{ row.ip_count }}">{{ row.ip_count }}</td>
                <td class="ops-cell">
                    <button class="menu-btn" type="button" aria-label="操作" onclick="toggleMenu(this,event)">
                        <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-more"/></svg>
                    </button>
                    <div class="menu">
                        <button type="button" data-username="{{ row.username|e }}" onclick="copyText(this.dataset.username,'已复制用户名')">复制用户名</button>
                        <button type="button" data-username="{{ row.username|e }}" onclick="copyPassword(this.dataset.username)">复制密码</button>
                        <button type="button" onclick="location.href='{{ url_for('user_detail', username=row.username) }}'">查看详情</button>
                        <button type="button" onclick="location.href='{{ url_for('export_user_csv', username=row.username) }}'">导出 CSV</button>
                        <form method="post" action="{{ url_for('toggle_user', username=row.username) }}">
                            <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
                            <button type="submit">{{ "启用" if not row.enabled else "禁用" }}用户</button>
                        </form>
                        <button type="button" data-username="{{ row.username|e }}" onclick="copyProxy(this.dataset.username,'socks5')">复制 SOCKS5 连接</button>
                        {% if http_port %}
                        <button type="button" data-username="{{ row.username|e }}" onclick="copyProxy(this.dataset.username,'http')">复制 HTTP 连接</button>
                        {% endif %}
                        <div class="sep"></div>
                        <form method="post" action="{{ url_for('delete_user', username=row.username) }}"
                              data-username="{{ row.username|e }}" onsubmit="return confirm('确定永久删除用户 '+this.dataset.username+'？\\n该用户的流量统计会保留，但账号将从 3proxy 移除。')">
                            <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
                            <button class="bad" type="submit">删除用户</button>
                        </form>
                    </div>
                </td>
            </tr>
            {% endfor %}
            </tbody>
        </table>
    </div>
    {% else %}
        <div class="empty">暂未配置任何用户。</div>
    {% endif %}
</section>

<div class="modal-scrim" id="addModal" onclick="if(event.target===this)closeModal(this)">
    <div class="modal" role="dialog" aria-label="新增用户">
        <h3>新增用户</h3>
        <p class="hint">创建后立即写入 3proxy 配置并生效。</p>
        <form class="stack" method="post" action="{{ url_for('add_user') }}">
            <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
            <div class="field">
                <label>用户名</label>
                <input class="input" name="username" maxlength="32" pattern="[A-Za-z0-9_.-]+"
                       placeholder="字母/数字/._-" required>
            </div>
            <div class="field">
                <label>密码</label>
                <input class="input" name="password" type="password" minlength="4" maxlength="64"
                       autocomplete="new-password" placeholder="至少 4 位" required>
            </div>
            <div class="modal-actions">
                <button class="btn" type="button" onclick="closeModal()">取消</button>
                <button class="btn primary" type="submit">创建用户</button>
            </div>
        </form>
    </div>
</div>

<footer class="footer">3proxy Panel · 私人管理</footer>
</main>
</div>
</body>
</html>
"""

    return render_template_string(
        template,
        rows=rows,
        online_count=online_count,
        enabled_count=enabled_total,
        user_bar=user_bar,
        online_bar=online_bar,
        today_bar=today_bar,
        month_bar=month_bar,
        month_day=month_day,
        month_days=month_days,
        total_today=total_today,
        total_month=total_month,
        proxy_host=proxy_host,
        csrf_token=CSRF_TOKEN,
        timezone=TZ_NAME,
    )


@app.route("/users/add", methods=["POST"])
@login_required
def add_user():
    validate_csrf()

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "").strip()

    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", username):
        flash("用户名格式不正确。", "error")
        return redirect_back()

    if (
        len(password) < 4
        or len(password) > 64
        or ":" in password
        or any(char.isspace() for char in password)
    ):
        flash(
            "密码必须为 4—64 个字符，且不能包含空格或冒号。",
            "error",
        )
        return redirect_back()

    with db_connection() as conn:
        exists = conn.execute(
            "SELECT 1 FROM users WHERE username = ?",
            (username,),
        ).fetchone()

        if exists:
            flash("该用户名已存在。", "error")
            return redirect_back()

        conn.execute(
            """
            INSERT INTO users(username, password, enabled, created_at)
            VALUES(?, ?, 1, ?)
            """,
            (username, password, int(datetime.now(TZ).timestamp())),
        )

    try:
        rebuild_users_config()
        log_activity(f"创建用户 {username}")
        flash(f"用户 {username} 创建成功。", "success")
    except Exception as exc:
        with db_connection() as conn:
            conn.execute(
                "DELETE FROM users WHERE username = ?",
                (username,),
            )

        flash(f"3proxy 配置更新失败，已回滚到之前状态：{exc}", "error")

    return redirect_back()


@app.route("/users/<username>/toggle", methods=["POST"])
@login_required
def toggle_user(username):
    validate_csrf()

    with db_connection() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE username = ?",
            (username,),
        ).fetchone()

        if not user:
            abort(404)

        new_state = 0 if user["enabled"] else 1

        conn.execute(
            "UPDATE users SET enabled = ? WHERE username = ?",
            (new_state, username),
        )

    try:
        rebuild_users_config()
        action = "启用" if new_state else "禁用"
        log_activity(f"{action}用户 {username}")
        flash(f"用户 {username} 已{action}。", "success")
    except Exception as exc:
        with db_connection() as conn:
            conn.execute(
                "UPDATE users SET enabled = ? WHERE username = ?",
                (user["enabled"], username),
            )

        flash(f"3proxy 配置更新失败，已回滚到之前状态：{exc}", "error")

    return redirect_back()


@app.route("/users/<username>/password", methods=["POST"])
@login_required
def change_password(username):
    validate_csrf()
    password = request.form.get("password", "").strip()

    if (
        len(password) < 4
        or len(password) > 64
        or ":" in password
        or any(char.isspace() for char in password)
    ):
        flash(
            "密码必须为 4—64 个字符，且不能包含空格或冒号。",
            "error",
        )
        return redirect_back()

    with db_connection() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE username = ?",
            (username,),
        ).fetchone()

        if not user:
            abort(404)

        old_password = user["password"]

        conn.execute(
            "UPDATE users SET password = ? WHERE username = ?",
            (password, username),
        )

    try:
        rebuild_users_config()
        log_activity(f"修改用户 {username} 的密码")
        flash(f"用户 {username} 的密码已修改。", "success")
    except Exception as exc:
        with db_connection() as conn:
            conn.execute(
                "UPDATE users SET password = ? WHERE username = ?",
                (old_password, username),
            )

        flash(f"3proxy 配置更新失败，已回滚到之前状态：{exc}", "error")

    return redirect_back()


@app.route("/users/<username>/delete", methods=["POST"])
@login_required
def delete_user(username):
    validate_csrf()

    with db_connection() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE username = ?",
            (username,),
        ).fetchone()

        if not user:
            abort(404)

        conn.execute(
            "DELETE FROM users WHERE username = ?",
            (username,),
        )

    try:
        rebuild_users_config()
        log_activity(f"删除用户 {username}")
        flash(f"用户 {username} 已删除。", "success")
    except Exception as exc:
        with db_connection() as conn:
            conn.execute(
                """
                INSERT INTO users(username, password, enabled, created_at)
                VALUES(?, ?, ?, ?)
                """,
                (
                    user["username"],
                    user["password"],
                    user["enabled"],
                    user["created_at"],
                ),
            )

        flash(f"3proxy 配置更新失败，已回滚到之前状态：{exc}", "error")

    return redirect_back()


def _proxy_ports():
    """从 3proxy 配置解析 (SOCKS5 端口, HTTP 端口)。HTTP 端口为 None 表示老配置没开。

    行首锚定跳过 # 注释行，否则注释掉的旧端口会被当成实际端口。
    """
    try:
        text = PROXY_CONFIG.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return "1234", None

    socks = re.search(r"^\s*socks\s+-p(\d+)", text, re.MULTILINE)
    http = re.search(r"^\s*proxy\s+-p(\d+)", text, re.MULTILINE)
    return (socks.group(1) if socks else "1234",
            http.group(1) if http else None)


def socks_port():
    return _proxy_ports()[0]


def http_proxy_port():
    """HTTP(S) 代理端口：对应配置里的 proxy -p<端口>。

    配置里没有 proxy 行（老版本安装、未升级）时返回 None —— 面板据此隐藏
    HTTP 连接串，避免复制出一个根本连不上的地址。
    """
    return _proxy_ports()[1]


def proxy_badge():
    """顶栏文案：装了 HTTP 代理就同时标出两种协议，老配置只标 SOCKS5。"""
    return "SOCKS5 + HTTP 代理" if _proxy_ports()[1] else "SOCKS5 代理"


@app.context_processor
def inject_proxy_ports():
    # HEADER 在三个页面里共用，端口信息统一从这里注入，避免逐个 render 传参漏掉
    socks, http = _proxy_ports()
    return {
        "proxy_badge": "SOCKS5 + HTTP 代理" if http else "SOCKS5 代理",
        "http_port": http,
        "socks_port_value": socks,
    }


ACTIVITY_LOG = APP_DIR / "activity.log"


def log_activity(text):
    # 项目动态：面板操作与 install.sh 系统事件共用此文件
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
        with open(ACTIVITY_LOG, "a", encoding="utf-8") as file:
            file.write(f"{stamp}  {text}\n")
    except OSError:
        pass


def read_activity(limit=200):
    try:
        with open(ACTIVITY_LOG, encoding="utf-8", errors="ignore") as file:
            return file.read().splitlines()[-limit:]
    except OSError:
        return []


def service_log(unit, lines=60):
    try:
        result = subprocess.run(
            [
                "journalctl",
                "-u",
                unit,
                "-n",
                str(lines),
                "--no-pager",
                "-o",
                "short-iso",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.stdout.strip().splitlines()
    except Exception:
        return []


def tail_log(path, lines=200):
    try:
        with open(path, "rb") as file:
            file.seek(0, 2)
            size = file.tell()
            file.seek(max(0, size - 256 * 1024))
            data = file.read().decode("utf-8", errors="ignore")
        return data.splitlines()[-lines:]
    except OSError:
        return []


@app.route("/users/<username>/proxy")
@login_required
def user_proxy(username):
    # 一键复制用：返回 socks5://user:pass@host:port 或 http://user:pass@host:port
    # ?scheme=http 取 HTTP(S) 代理连接串；配置里没有 proxy 行时 404（不返回连不上的地址）
    scheme = (request.args.get("scheme") or "socks5").lower()
    if scheme not in ("socks5", "http"):
        abort(400)

    with db_connection() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE username = ?",
            (username,),
        ).fetchone()

    if not user:
        abort(404)

    if scheme == "http":
        port = http_proxy_port()
        if not port:
            abort(404)
    else:
        port = socks_port()

    auth = quote(username, safe="") + ":" + quote(user["password"], safe="")
    # 用 urlparse 取主机名:直接 split(":") 在 IPv6 字面量(如 [::1]:18080)下会得到 "["
    host = urlparse("//" + request.host).hostname or request.host
    if ":" in host:
        host = f"[{host}]"  # IPv6 字面量在 URL 里必须带方括号
    return f"{scheme}://{auth}@{host}:{port}"


@app.route("/users/<username>/password", methods=["GET"])
@login_required
def user_password(username):
    # 一键复制用：返回明文密码（密码不渲染进页面，由前端按需取）
    with db_connection() as conn:
        user = conn.execute(
            "SELECT password FROM users WHERE username = ?",
            (username,),
        ).fetchone()

    if not user:
        abort(404)
    return user["password"]


def export_csv_response(username=None, hours=None):
    parse_log_incrementally()

    query = (
        "SELECT ts, username, client_ip, target, download, upload, host "
        "FROM traffic"
    )
    conditions = []
    params = []

    if username:
        conditions.append("username = ?")
        params.append(username)

    if hours:
        cutoff = int(datetime.now(TZ).timestamp()) - int(hours) * 3600
        conditions.append("ts >= ?")
        params.append(cutoff)

    if conditions:
        query += " WHERE " + " AND ".join(conditions)

    query += " ORDER BY ts DESC"

    stamp = datetime.now(TZ).strftime("%Y%m%d")
    window = f"{hours}h" if hours else "all"
    filename = f"3proxy-{username or 'all'}-{window}-{stamp}.csv"

    # 先执行查询(出错时仍能正常返回 500),再逐行流式输出,
    # 避免把整张流量表 fetchall 进内存(与连接日志下载同样的处理)
    conn = db_connection()
    try:
        cursor = conn.execute(query, tuple(params))
    except Exception:
        conn.close()
        raise

    def generate():
        try:
            buffer = io.StringIO()
            writer = csv.writer(buffer)

            def row_text(values):
                buffer.seek(0)
                buffer.truncate(0)
                writer.writerow(values)
                return buffer.getvalue()

            yield "\ufeff" + row_text(
                ["时间", "用户名", "客户端IP", "目标", "域名", "下载(字节)", "上传(字节)"]
            )

            for row in cursor:
                yield row_text(
                    [
                        datetime.fromtimestamp(row["ts"], TZ).strftime(
                            "%Y-%m-%d %H:%M:%S"
                        ),
                        row["username"],
                        row["client_ip"],
                        row["target"],
                        row["host"] or "",
                        row["download"],
                        row["upload"],
                    ]
                )
        finally:
            conn.close()

    return Response(
        generate(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename={filename}"
        },
    )


@app.route("/export.csv")
@login_required
def export_csv():
    return export_csv_response(None, request.args.get("h", type=int))


@app.route("/users/<username>/export.csv")
@login_required
def export_user_csv(username):
    with db_connection() as conn:
        exists = conn.execute(
            "SELECT 1 FROM users WHERE username = ?",
            (username,),
        ).fetchone()

    if not exists:
        abort(404)

    return export_csv_response(username)


@app.route("/logs/download")
@login_required
def logs_download():
    # 系统级连接日志下载（3proxy access.log 原始行，按时间窗过滤）
    hours = request.args.get("h", type=int)
    cutoff = (
        int(datetime.now(TZ).timestamp()) - int(hours) * 3600 if hours else None
    )
    def generate():
        # 流式逐行输出,避免大日志整体载入内存
        try:
            with LOG_PATH.open("rb") as file:
                for raw in file:
                    line = raw.decode("utf-8", errors="ignore").rstrip()
                    if cutoff is not None:
                        match = re.match(r"^L(\d+)", line)
                        if not match or int(match.group(1)) < cutoff:
                            continue
                    yield line + "\n"
        except OSError:
            pass

    stamp = datetime.now(TZ).strftime("%Y%m%d")
    window = f"{hours}h" if hours else "all"
    filename = f"3proxy-log-{window}-{stamp}.txt"

    return Response(
        generate(),
        mimetype="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename={filename}"
        },
    )


@app.route("/logs")
@login_required
def logs_page():
    # 系统级日志中心：项目动态 / 运行日志 / 流量
    parse_log_incrementally()
    _, day_start, month_start = time_boundaries()

    with db_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM users ORDER BY username"
        ).fetchall()

        totals = conn.execute(
            """
            SELECT COALESCE(SUM(download), 0) AS dl,
                   COALESCE(SUM(upload), 0) AS ul,
                   COALESCE(SUM(CASE WHEN ts >= ? THEN download + upload ELSE 0 END), 0) AS today,
                   COALESCE(SUM(CASE WHEN ts >= ? THEN download + upload ELSE 0 END), 0) AS month
            FROM traffic
            """,
            (day_start, month_start),
        ).fetchone()

        now_dt = datetime.now(TZ)
        cutoff30 = int(
            (now_dt - timedelta(days=29))
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
        )

        day_rows = conn.execute(
            """
            SELECT local_day(ts) AS day,
                   COALESCE(SUM(download), 0) AS dl,
                   COALESCE(SUM(upload), 0) AS ul
            FROM traffic WHERE ts >= ?
            GROUP BY day
            """,
            (cutoff30,),
        ).fetchall()

        hour_rows = conn.execute(
            """
            SELECT local_hour(ts) AS hour,
                   COALESCE(SUM(download + upload), 0) AS total
            FROM traffic WHERE ts >= ?
            GROUP BY hour
            """,
            (cutoff30,),
        ).fetchall()

        user_rows = conn.execute(
            """
            SELECT username,
                   COALESCE(SUM(CASE WHEN ts >= ? THEN download + upload ELSE 0 END), 0) AS today,
                   COALESCE(SUM(CASE WHEN ts >= ? THEN download + upload ELSE 0 END), 0) AS month,
                   COALESCE(SUM(download + upload), 0) AS total
            FROM traffic
            GROUP BY username
            ORDER BY total DESC
            """,
            (day_start, month_start),
        ).fetchall()

    day_map = {
        row["day"]: (int(row["dl"] or 0), int(row["ul"] or 0))
        for row in day_rows
    }
    days = []

    for offset in range(29, -1, -1):
        day_key = (now_dt.date() - timedelta(days=offset)).strftime(
            "%Y-%m-%d"
        )
        dl, ul = day_map.get(day_key, (0, 0))
        days.append(
            {"date": day_key, "download": dl, "upload": ul, "total": dl + ul}
        )

    day_max = max((day["total"] for day in days), default=1) or 1

    for day in days:
        day["pct_total"] = (
            max(2, round(day["total"] / day_max * 100)) if day["total"] else 0
        )
        if day["total"]:
            day["pct_down"] = round(day["download"] / day["total"] * 100)
            day["pct_up"] = 100 - day["pct_down"]
        else:
            day["pct_down"] = day["pct_up"] = 0

    hour_map = {
        int(row["hour"]): int(row["total"] or 0) for row in hour_rows
    }
    hours = [
        {"hour": hour, "total": hour_map.get(hour, 0)} for hour in range(24)
    ]
    hour_max = max((hour["total"] for hour in hours), default=1) or 1
    peak_hour = max(hours, key=lambda hour: hour["total"])

    for hour in hours:
        hour["pct"] = (
            max(2, round(hour["total"] / hour_max * 100))
            if hour["total"]
            else 0
        )
        hour["is_peak"] = (
            hour["hour"] == peak_hour["hour"] and hour["total"] > 0
        )
        # 柱高用像素而不是百分比：父容器是 flex-end，百分比高度算出来的基准高度是 0
        hour["px"] = max(2, round(hour["total"] / hour_max * 150)) if hour["total"] else 2

    activity_lines = read_activity()
    svc_lines = (
        ["— 3proxy —"]
        + service_log("3proxy")
        + ["", "— 面板 —"]
        + service_log("3proxy-dashboard")
    )
    conn_lines = tail_log(LOG_PATH)

    template = """
<!doctype html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>日志与动态 · 3proxy 管理面板</title>
""" + base_style() + """
</head>
<body>
<div class="shell">
""" + HEADER + """
<main class="main">

<section class="section" id="activity" style="margin-top:0">
    <div class="section-h">
        <div>
            <h2><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-activity"/></svg>项目动态</h2>
            <p class="hint">安装、更新与全部管理操作的变更记录。</p>
        </div>
    </div>
    {% if activity_lines %}
    <div class="act-list">
        {% for line in activity_lines|reverse %}
        {% set parts = line.split('  ', 1) %}
        <div class="act-row">
            <span class="t">{{ parts[0] }}</span>
            <span>{{ parts[1] if parts|length > 1 else line }}</span>
        </div>
        {% endfor %}
    </div>
    {% else %}
        <div class="empty">暂无动态记录。</div>
    {% endif %}
</section>

<section class="section" id="runtime">
    <div class="section-h">
        <div>
            <h2>运行日志</h2>
            <p class="hint">服务运行日志与最近连接日志。</p>
        </div>
    </div>
    <div class="detail-grid">
        <div>
            <p class="hint" style="margin:0 0 8px">服务日志（journalctl）</p>
            <div class="log-box">{{ svc_lines|join("\\n") }}</div>
        </div>
        <div>
            <div class="section-h" style="margin:0 0 8px">
                <p class="hint" style="margin:0">连接日志（access.log 最近 200 行）</p>
                <div class="ops">
                    <button class="btn ghost" type="button" onclick="location.href='{{ url_for('logs_download', h=1) }}'">1h</button>
                    <button class="btn ghost" type="button" onclick="location.href='{{ url_for('logs_download', h=24) }}'">24h</button>
                    <button class="btn ghost" type="button" onclick="location.href='{{ url_for('logs_download', h=72) }}'">3日</button>
                    <button class="btn ghost" type="button" onclick="location.href='{{ url_for('logs_download') }}'">全部</button>
                </div>
            </div>
            <div class="log-box">{{ conn_lines|join("\\n") or "暂无连接日志。" }}</div>
        </div>
    </div>
</section>

<section class="section" id="traffic">
    <div class="section-h">
        <div>
            <h2><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-chart"/></svg>流量</h2>
            <p class="hint">整机流量概览（下载 + 上传）。</p>
        </div>
    </div>
    <div class="kpis">
        <div class="metric">
            <div class="label"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-activity"/></svg>今日流量</div>
            <div class="value">{{ total_today|bytes }}</div>
            <div class="extra">时区 {{ timezone }}</div>
        </div>
        <div class="metric">
            <div class="label"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-chart"/></svg>本月流量</div>
            <div class="value">{{ total_month|bytes }}</div>
            <div class="extra">自然月合计</div>
        </div>
        <div class="metric">
            <div class="label"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-server"/></svg>累计流量</div>
            <div class="value">{{ total_all|bytes }}</div>
            <div class="extra">↓ {{ total_download|bytes }} · ↑ {{ total_upload|bytes }}</div>
        </div>
        <div class="metric">
            <div class="label"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-users"/></svg>峰值时段</div>
            <div class="value mono">{{ "%02d:00"|format(peak_hour.hour) }}</div>
            <div class="extra">{% if peak_hour.total %}近 30 天最忙小时 · {{ peak_hour.total|bytes }}{% else %}近 30 天暂无流量{% endif %}</div>
        </div>
    </div>

    <div class="detail-grid">
        <div class="form-body">
            <p class="hint" style="margin:0 0 10px">近 30 天趋势（下下载 · 上上传）</p>
            <div class="day-cols">
                {% for day in days %}
                <div class="day-col" title="{{ day.date }}  ↓ {{ day.download|bytes }}  ↑ {{ day.upload|bytes }}">
                    <div class="amt">{{ day.total|bytes }}</div>
                    {% if day.pct_total %}
                    <div class="stack-bar" style="height:{{ day.pct_total }}%">
                        <i class="up" style="height:{{ day.pct_up }}%"></i>
                        <i class="down" style="height:{{ day.pct_down }}%"></i>
                    </div>
                    {% else %}
                    <div class="stack-bar" style="height:2px"></div>
                    {% endif %}
                    <div class="lbl">{% if loop.index0 % 6 == 0 %}{{ day.date[5:] }}{% endif %}</div>
                </div>
                {% endfor %}
            </div>
        </div>
        <div class="form-body">
            <p class="hint" style="margin:0 0 10px">24 小时分布（近 30 天）</p>
            <div class="hour-cols">
                {% for hour in hours %}
                <div class="hour-col {{ 'peak' if hour.is_peak else '' }}"
                     title="{{ "%02d:00"|format(hour.hour) }} · {{ hour.total|bytes }}">
                    <div class="bar" style="height:{{ hour.pct }}%"></div>
                    <div class="lbl">{% if hour.hour % 3 == 0 %}{{ hour.hour }}{% endif %}</div>
                </div>
                {% endfor %}
            </div>
        </div>
    </div>

    <div class="table-wrap" style="margin-top:12px">
        <table>
            <thead>
            <tr>
                <th>用户</th>
                <th class="num">今日</th>
                <th class="num">本月</th>
                <th class="num">累计</th>
                <th class="num">操作</th>
            </tr>
            </thead>
            <tbody>
            {% for row in user_rows %}
            <tr>
                <td><a class="user-name" href="{{ url_for('user_detail', username=row.username) }}">{{ row.username }}</a></td>
                <td class="num">{{ row.today|bytes }}</td>
                <td class="num">{{ row.month|bytes }}</td>
                <td class="num">{{ row.total|bytes }}</td>
                <td class="num"><a class="btn ghost" href="{{ url_for('user_detail', username=row.username) }}">分析</a></td>
            </tr>
            {% endfor %}
            </tbody>
        </table>
    </div>
</section>

<footer class="footer">3proxy Panel · 私人管理</footer>
</main>
</div>
</body>
</html>
"""

    return render_template_string(
        template,
        activity_lines=activity_lines,
        svc_lines=svc_lines,
        conn_lines=conn_lines,
        days=days,
        hours=hours,
        peak_hour=peak_hour,
        user_rows=user_rows,
        total_today=int(totals["today"] or 0),
        total_month=int(totals["month"] or 0),
        total_download=int(totals["dl"] or 0),
        total_upload=int(totals["ul"] or 0),
        total_all=int(totals["dl"] or 0) + int(totals["ul"] or 0),
        timezone=TZ_NAME,
    )


# 热力/环图都用 CSS 变量（--heat-0..5 / --mix-1..6）着色，
# 这样切深色主题时颜色自动跟着换，不必为两套主题各渲染一遍页面。
HEAT_LEVELS = 5
MIX_SLOTS = 6


def _svg_escape(text):
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def build_trend_svg(buckets, width=1100, height=320):
    """把 (ts, up, down) 序列画成双折线 SVG。

    不引前端图表库：面板跑在 512M 小机器上，多一个 CDN 依赖就多一种出错方式，
    而且离线环境根本拉不到。这里手写 path，够用且零依赖。
    """
    if not buckets:
        return (
            '<div class="chart-empty">'
            '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">'
            '<use href="#i-chart"/></svg><span>暂无数据</span></div>'
        )

    padding_left, padding_right = 74, 74
    padding_top, padding_bottom = 24, 36
    inner_w = width - padding_left - padding_right
    inner_h = height - padding_top - padding_bottom

    ups = [bucket[1] for bucket in buckets]
    downs = [bucket[2] for bucket in buckets]
    # 上传和下载经常差一两个数量级（下载几百 MB、上传几 MB）。
    # 共用一个纵轴时上传线会整条贴地，看着像「没数据」，所以两条线各自归一化，
    # 图注里同时给出两个纵轴顶值。
    up_top = max(ups) or 1
    down_top = max(downs) or 1
    top_value = max(up_top, down_top) or 1

    count = len(buckets)

    def x_at(index):
        if count <= 1:
            return padding_left + inner_w / 2
        return padding_left + inner_w * index / (count - 1)

    def y_at(value, top=None):
        base = top or top_value
        return padding_top + inner_h - (value / base * inner_h)

    up_points = " ".join(
        f"{x_at(i):.1f},{y_at(v, up_top):.1f}" for i, v in enumerate(ups)
    )
    down_points = " ".join(
        f"{x_at(i):.1f},{y_at(v, down_top):.1f}" for i, v in enumerate(downs)
    )
    area_path = (
        "M" + down_points.replace(" ", " L")
        + f" L{x_at(count - 1):.1f},{y_at(0, down_top):.1f}"
        + f" L{x_at(0):.1f},{y_at(0, down_top):.1f} Z"
    )

    parts = [
        f'<svg class="trend-svg" viewBox="0 0 {width} {height}" role="img" '
        'aria-label="近 7 日按小时的上传与下载增量">'
    ]

    # 横向网格画 5 条（视觉密度合适），但刻度文字只标 0 / 中 / 顶三档：
    # SVG 里的 font-size 是 viewBox 单位，5 个刻度在 280px 高的图里会挤成一团。
    for ratio in (0, 0.25, 0.5, 0.75, 1):
        y = y_at(top_value * ratio)
        parts.append(
            f'<line x1="{padding_left}" x2="{width - padding_right}" '
            f'y1="{y:.1f}" y2="{y:.1f}" stroke="var(--line)" stroke-width="1"/>'
        )
    # 左轴=下载，右轴=上传（两条线各自归一化，必须有两个刻度说明）
    for ratio in (0, 0.5, 1):
        y = y_at(down_top * ratio, down_top)
        parts.append(
            f'<text x="{padding_left - 10}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-size="11" fill="var(--faint)" font-family="var(--mono)">'
            f"{_svg_escape(format_bytes(down_top * ratio))}</text>"
        )
        parts.append(
            f'<text x="{width - padding_right + 8}" y="{y + 4:.1f}" text-anchor="start" '
            f'font-size="11" fill="var(--faint)" font-family="var(--mono)">'
            f"{_svg_escape(format_bytes(up_top * ratio))}</text>"
        )
    # 两轴的单位可能不同（MB vs KB），必须标明哪边是哪条线
    parts.append(
        f'<text x="{padding_left - 10}" y="{padding_top - 10}" text-anchor="end" '
        f'font-size="11" fill="var(--faint)" font-family="var(--mono)">下载</text>'
    )
    parts.append(
        f'<text x="{width - padding_right + 8}" y="{padding_top - 10}" '
        f'text-anchor="start" font-size="11" fill="var(--faint)" '
        f'font-family="var(--mono)">上传</text>'
    )

    parts.append(f'<path d="{area_path}" fill="var(--accent)" opacity="0.12"/>')
    parts.append(
        f'<polyline fill="none" stroke="var(--muted)" stroke-width="2" '
        f'points="{up_points}"/>'
    )
    parts.append(
        f'<polyline fill="none" stroke="var(--accent)" stroke-width="2.5" '
        f'points="{down_points}"/>'
    )

    # 峰值点：取两条线里真正最高的那个点，红点/标签/纵轴指向同一处
    # 峰值取「相对自己那条轴最高」的点，否则会因为下载量级大而永远只标下载
    peak_index = max(
        range(count),
        key=lambda i: max(ups[i] / up_top, downs[i] / down_top),
    )
    peak_value = max(ups[peak_index], downs[peak_index])
    if peak_value:
        peak_x = x_at(peak_index)
        peak_y = min(
            y_at(ups[peak_index], up_top), y_at(downs[peak_index], down_top)
        )
        parts.append(
            f'<circle cx="{peak_x:.1f}" cy="{peak_y:.1f}" r="4.5" fill="var(--bad)"/>'
        )
        # 峰值贴着顶部时标签放到点下方，否则压在顶部刻度文字上
        label_y = peak_y + 22 if peak_y < padding_top + 22 else peak_y - 10
        label_x = min(max(peak_x, padding_left + 40), width - padding_right - 40)
        parts.append(
            f'<text x="{label_x:.1f}" y="{label_y:.1f}" text-anchor="middle" '
            f'font-size="12" font-weight="700" fill="var(--bad)" '
            f'font-family="var(--mono)">峰值 {_svg_escape(format_bytes(peak_value))}</text>'
        )

    # 时间轴：最多 5 个刻度，避免挤成一团
    tick_count = min(5, count)
    for i in range(tick_count):
        index = 0 if tick_count <= 1 else round(i * (count - 1) / (tick_count - 1))
        stamp = datetime.fromtimestamp(buckets[index][0], TZ)
        parts.append(
            f'<text x="{x_at(index):.1f}" y="{height - 10}" text-anchor="middle" '
            f'font-size="11" fill="var(--faint)" font-family="var(--mono)">'
            f"{stamp.strftime('%m/%d %H:00')}</text>"
        )

    parts.append("</svg>")
    return "".join(parts)


def build_mix_svg(pieces, total, size=170):
    """站点构成的环形图。纯 path 弧线，不依赖任何图表库。"""
    if not pieces or not total:
        return ""

    import math

    radius = size / 2 - 6
    center = size / 2
    stroke = 26
    circumference = 2 * math.pi * radius
    parts = [
        f'<svg class="mix-svg" viewBox="0 0 {size} {size}" role="img" '
        'aria-label="站点流量构成">',
        f'<circle cx="{center}" cy="{center}" r="{radius}" fill="none" '
        f'stroke="var(--surface-3)" stroke-width="{stroke}"/>',
    ]

    offset = 0.0
    for piece in pieces:
        share = piece["total"] / total if total else 0
        length = circumference * share
        parts.append(
            f'<circle cx="{center}" cy="{center}" r="{radius}" fill="none" '
            f'stroke="var(--mix-{piece["slot"]})" stroke-width="{stroke}" '
            f'stroke-dasharray="{length:.2f} {circumference - length:.2f}" '
            f'stroke-dashoffset="{-offset:.2f}" '
            f'transform="rotate(-90 {center} {center})"/>'
        )
        offset += length

    parts.append(
        f'<text x="{center}" y="{center - 4}" text-anchor="middle" '
        f'font-size="13" fill="var(--muted)">合计</text>'
    )
    parts.append(
        f'<text x="{center}" y="{center + 16}" text-anchor="middle" '
        f'font-size="15" font-weight="700" fill="var(--text)" '
        f'font-family="var(--mono)">{_svg_escape(format_bytes(total))}</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


@app.route("/users/<username>")
@login_required
def user_detail(username):
    parse_log_incrementally()
    _, day_start, month_start = time_boundaries()

    with db_connection() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE username = ?",
            (username,),
        ).fetchone()

        if not user:
            abort(404)

        recent_rows = conn.execute(
            """
            SELECT ts, client_ip, target, download, upload
            FROM traffic
            WHERE username = ?
            ORDER BY ts DESC
            LIMIT 30
            """,
            (username,),
        ).fetchall()

        totals = conn.execute(
            """
            SELECT COALESCE(SUM(download), 0) AS dl,
                   COALESCE(SUM(upload), 0) AS ul
            FROM traffic WHERE username = ?
            """,
            (username,),
        ).fetchone()

        today_month = conn.execute(
            """
            SELECT COALESCE(SUM(CASE WHEN ts >= ? THEN download + upload ELSE 0 END), 0) AS today,
                   COALESCE(SUM(CASE WHEN ts >= ? THEN download + upload ELSE 0 END), 0) AS month
            FROM traffic WHERE username = ?
            """,
            (day_start, month_start, username),
        ).fetchone()

        month_all = conn.execute(
            "SELECT COALESCE(SUM(download + upload), 0) FROM traffic WHERE ts >= ?",
            (month_start,),
        ).fetchone()[0]

        now_dt = datetime.now(TZ)
        cutoff30 = int(
            (now_dt - timedelta(days=29))
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
        )

        day_rows = conn.execute(
            """
            SELECT local_day(ts) AS day,
                   COALESCE(SUM(download), 0) AS dl,
                   COALESCE(SUM(upload), 0) AS ul
            FROM traffic
            WHERE username = ? AND ts >= ?
            GROUP BY day
            """,
            (username, cutoff30),
        ).fetchall()

        hour_rows = conn.execute(
            """
            SELECT local_hour(ts) AS hour,
                   COALESCE(SUM(download + upload), 0) AS total
            FROM traffic
            WHERE username = ? AND ts >= ?
            GROUP BY hour
            """,
            (username, cutoff30),
        ).fetchall()

        site_rows = conn.execute(
            """
            SELECT COALESCE(NULLIF(host, ''), target) AS site,
                   COUNT(*) AS hits,
                   COALESCE(SUM(upload), 0) AS ul,
                   COALESCE(SUM(download), 0) AS dl,
                   COALESCE(SUM(upload + download), 0) AS total,
                   MAX(ts) AS last_ts
            FROM traffic
            WHERE username = ?
            GROUP BY site
            ORDER BY total DESC
            LIMIT 15
            """,
            (username,),
        ).fetchall()

        ip_rows = conn.execute(
            """
            SELECT client_ip, COUNT(*) AS hits,
                   COALESCE(SUM(upload + download), 0) AS total,
                   MAX(ts) AS last_ts
            FROM traffic
            WHERE username = ?
            GROUP BY client_ip
            ORDER BY total DESC
            LIMIT 10
            """,
            (username,),
        ).fetchall()

        # 近 7 天 × 24 小时：热力图直接用 (日, 小时) 分桶，SQL 侧聚合比拉明细省得多
        cutoff7 = int(
            (now_dt - timedelta(days=6))
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
        )
        heat_rows = conn.execute(
            """
            SELECT local_day(ts) AS day,
                   local_hour(ts) AS hour,
                   COALESCE(SUM(download + upload), 0) AS total
            FROM traffic
            WHERE username = ? AND ts >= ?
            GROUP BY day, hour
            """,
            (username, cutoff7),
        ).fetchall()

        # 趋势序列：近 7 天按小时的上/下行，用来画两条折线。
        # 分桶用 local_hour_key（面板自己的时区函数）：SQLite 的
        # strftime('%s', datetime(ts,'unixepoch','localtime')) 会静默返回 NULL，
        # 结果是整张图空着却不报错。
        trend_rows = conn.execute(
            """
            SELECT local_hour_key(ts) AS bucket,
                   COALESCE(SUM(upload), 0) AS up,
                   COALESCE(SUM(download), 0) AS down
            FROM traffic
            WHERE username = ? AND ts >= ?
            GROUP BY bucket
            ORDER BY bucket
            """,
            (username, cutoff7),
        ).fetchall()

        # 工作日 / 周末：按本地星期几分（0=周日），只看近 30 天
        weekday_rows = conn.execute(
            """
            SELECT local_weekday(ts) AS wd,
                   COALESCE(SUM(download + upload), 0) AS total
            FROM traffic
            WHERE username = ? AND ts >= ?
            GROUP BY wd
            """,
            (username, cutoff30),
        ).fetchall()

        # 白天 / 夜间：07:00–23:00 之外算夜间
        daynight_rows = conn.execute(
            """
            SELECT local_hour(ts) AS hour,
                   COALESCE(SUM(download + upload), 0) AS total
            FROM traffic
            WHERE username = ? AND ts >= ?
            GROUP BY hour
            """,
            (username, cutoff30),
        ).fetchall()

    recent = [
        {
            "time": datetime.fromtimestamp(row["ts"], TZ).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "ip": row["client_ip"],
            "target": row["target"],
            "download": row["download"],
            "upload": row["upload"],
        }
        for row in recent_rows
    ]

    day_map = {
        row["day"]: (int(row["dl"] or 0), int(row["ul"] or 0))
        for row in day_rows
    }
    days = []

    for offset in range(29, -1, -1):
        day_key = (now_dt.date() - timedelta(days=offset)).strftime(
            "%Y-%m-%d"
        )
        dl, ul = day_map.get(day_key, (0, 0))
        days.append(
            {
                "date": day_key,
                "download": dl,
                "upload": ul,
                "total": dl + ul,
            }
        )

    day_max = max((day["total"] for day in days), default=1) or 1

    for day in days:
        day["pct_total"] = (
            max(2, round(day["total"] / day_max * 100)) if day["total"] else 0
        )
        if day["total"]:
            day["pct_down"] = round(day["download"] / day["total"] * 100)
            day["pct_up"] = 100 - day["pct_down"]
        else:
            day["pct_down"] = day["pct_up"] = 0

    # 只显示「有数据的日子」那一段：30 天里前 20 天没流量时，
    # 柱子会被压在最右边一小条，左边全是空白，看起来像图坏了。
    if any(day["total"] for day in days):
        first_active = next(i for i, day in enumerate(days) if day["total"])
        start = min(first_active, len(days) - 7)
        days = days[max(0, start):]

    # 30 列挤在一张卡片里，逐列标数值必然重叠 —— 只在最忙那天标一次。
    # 用日期字符串比对而不是对象身份：max() 返回的是列表里的引用没错，
    # 但这里图省事写成值比较更稳（复制/再加工后也不会失效）。
    busy_date = max(days, key=lambda day: day["total"], default={}).get("date")
    for day in days:
        day["is_busy"] = bool(
            busy_date and day["date"] == busy_date and day["total"]
        )

    hour_map = {
        int(row["hour"]): int(row["total"] or 0) for row in hour_rows
    }
    hours = [
        {"hour": hour, "total": hour_map.get(hour, 0)} for hour in range(24)
    ]
    hour_max = max((hour["total"] for hour in hours), default=1) or 1
    peak_hour = max(hours, key=lambda hour: hour["total"])

    for hour in hours:
        hour["pct"] = (
            max(2, round(hour["total"] / hour_max * 100))
            if hour["total"]
            else 0
        )
        hour["is_peak"] = (
            hour["hour"] == peak_hour["hour"] and hour["total"] > 0
        )
        # 柱高用像素而不是百分比：父容器是 flex-end，百分比高度在这种容器里
        # 基准高度算成 0，柱子会缩成一条线。总量为 0 时留 2px 的基线。
        hour["px"] = (
            max(2, round(hour["total"] / hour_max * 150)) if hour["total"] else 2
        )

    def fmt_ts(value):
        return (
            datetime.fromtimestamp(value, TZ).strftime("%m-%d %H:%M")
            if value
            else "—"
        )

    sites = [
        {
            "site": row["site"],
            "hits": row["hits"],
            "download": int(row["dl"] or 0),
            "upload": int(row["ul"] or 0),
            "total": int(row["total"] or 0),
            "last": fmt_ts(row["last_ts"]),
        }
        for row in site_rows
    ]
    ips = [
        {
            "ip": row["client_ip"],
            "hits": row["hits"],
            "total": int(row["total"] or 0),
            "last": fmt_ts(row["last_ts"]),
        }
        for row in ip_rows
    ]

    today_total = int(today_month["today"] or 0)
    month_total = int(today_month["month"] or 0)
    total_download = int(totals["dl"] or 0)
    total_upload = int(totals["ul"] or 0)
    share = round(month_total / month_all * 100, 1) if month_all else 0.0

    # ---- 卡片里的对比条 ----
    grand_total = total_download + total_upload
    if grand_total:
        down_share = round(total_download / grand_total * 100)
        up_share = 100 - down_share
    else:
        down_share = up_share = 0
    # 今天的量占本月多少：只是相对参照，不是配额
    today_bar = round(today_total / month_total * 100) if month_total else 0
    # 峰值时段条的参照必须是「别的时段」，不能拿峰值除以峰值：
    # 除数写成 max(hours) 时分子分母同一个数，条永远是满的（纯装饰）。
    # 改成「最忙那小时占近 30 天总量的比例」，一眼能看出流量集中度。
    thirty_total = sum(hour["total"] for hour in hours)
    peak_pct = (
        round(peak_hour["total"] / thirty_total * 100) if thirty_total else 0
    )
    now_ts = int(now_dt.timestamp())

    # ---- 近 7 日时段热力 ----
    heat_map = {}
    for row in heat_rows:
        try:
            heat_map[(row["day"], int(row["hour"]))] = int(row["total"] or 0)
        except (TypeError, ValueError):
            continue

    heat_days = []
    for offset in range(6, -1, -1):
        date = (now_dt - timedelta(days=offset)).date()
        key = date.strftime("%Y-%m-%d")
        weekday_cn = "一二三四五六日"[date.weekday()]
        heat_days.append({
            "label": f"{date.day}·周{weekday_cn}",
            "key": key,
            "cells": [
                {"hour": hour, "total": heat_map.get((key, hour), 0)}
                for hour in range(24)
            ],
        })

    heat_peak = max(
        (cell["total"] for day in heat_days for cell in day["cells"]),
        default=0,
    )
    now_key = now_dt.strftime("%Y-%m-%d")

    # 峰值只标第一个最高的格子：直接比数值会让所有并列最高的格子一起描边
    peak_cell = None
    for day in heat_days:
        for cell in day["cells"]:
            if cell["total"] and (
                peak_cell is None or cell["total"] > peak_cell["total"]
            ):
                peak_cell = cell

    for day in heat_days:
        for cell in day["cells"]:
            value = cell["total"]
            cell["peak"] = cell is peak_cell
            cell["now"] = day["key"] == now_key and cell["hour"] == now_dt.hour
            cell["title"] = (
                f"{day['label']} {cell['hour']:02d}:00 · {format_bytes(value)}"
            )
            # 只有 6 档：0（空）或 1..5。类名交给模板，颜色由 CSS 变量决定
            cell["level"] = (
                max(1, min(HEAT_LEVELS, round(value / heat_peak * HEAT_LEVELS)))
                if value and heat_peak else 0
            )

    # ---- 近 7 日增量趋势（按小时）----
    trend_buckets = [
        (int(row["bucket"]), int(row["up"] or 0), int(row["down"] or 0))
        for row in trend_rows
        if row["bucket"] is not None
    ]
    trend_svg = build_trend_svg(trend_buckets)
    trend_note = ""
    if trend_buckets:
        ups = [bucket[1] for bucket in trend_buckets]
        downs = [bucket[2] for bucket in trend_buckets]
        trend_note = (
            f"纵轴顶 {format_bytes(max(max(ups), max(downs)))}，"
            "按小时聚合上传与下载。"
        )

    # ---- 站点构成（取 Top 5，其余归「其他」）----
    mix = []
    mix_svg = ""
    if sites:
        site_total = sum(item["total"] for item in sites)
        top = sites[:5]
        rest = site_total - sum(item["total"] for item in top)
        pieces = [
            {
                "label": item["site"],
                "total": item["total"],
                "pct": round(item["total"] / site_total * 100, 1),
                "slot": (index % MIX_SLOTS) + 1,
            }
            for index, item in enumerate(top)
        ]
        if rest > 0:
            pieces.append({
                "label": "其他",
                "total": rest,
                "pct": round(rest / site_total * 100, 1),
                "slot": min(len(top), MIX_SLOTS - 1) + 1,
            })
        mix = pieces
        mix_svg = build_mix_svg(pieces, site_total)

    top_sites = [
        {"site": item["site"], "total": item["total"],
         "pct": round(item["total"] / max(sites[0]["total"], 1) * 100)}
        for item in sites[:8]
    ]

    # ---- 客户端卡片（是否在线看最近 3 分钟）----
    # 直接复用上面已格式化的 ips（字段是 ip/last），原始行的 last_ts 另外取
    raw_ip_last = {
        row["client_ip"]: int(row["last_ts"] or 0) for row in ip_rows
    }
    client_cards = [
        {
            "ip": item["ip"],
            "hits": item["hits"],
            "total": item["total"],
            "last": item["last"],
            "online": bool(now_ts - raw_ip_last.get(item["ip"], 0) <= 180),
        }
        for item in ips
    ]

    # ---- 白天 / 夜间、工作日 / 周末 ----
    day_volume = 0
    night_volume = 0
    for row in daynight_rows:
        try:
            hour = int(row["hour"])
        except (TypeError, ValueError):
            continue
        value = int(row["total"] or 0)
        if 7 <= hour < 23:
            day_volume += value
        else:
            night_volume += value
    day_night_total = day_volume + night_volume
    day_share = round(day_volume / day_night_total * 100) if day_night_total else 0
    day_night_text = (
        f"白天 {day_share}% · 夜间 {100 - day_share}%" if day_night_total else "暂无数据"
    )

    weekend_volume = 0
    weekday_volume = 0
    for row in weekday_rows:
        try:
            wd = int(row["wd"])
        except (TypeError, ValueError):
            continue
        value = int(row["total"] or 0)
        if wd in (0, 6):
            weekend_volume += value
        else:
            weekday_volume += value
    week_total = weekday_volume + weekend_volume
    week_share = round(weekday_volume / week_total * 100) if week_total else 0
    week_text = (
        f"工作日 {week_share}% · 周末 {100 - week_share}%" if week_total else "暂无数据"
    )

    # ---- 一句话总结 ----
    if month_total:
        summary = (
            f"{username} 本月用了 {format_bytes(month_total)}（占整机 {share}%），"
            f"近 30 天最忙时段 {peak_hour['hour']:02d}:00"
        )
        if heat_peak:
            summary += f"，最近 7 天峰值约 {format_bytes(heat_peak)}/小时"
        summary += "。"
    else:
        summary = f"{username} 本月还没有流量记录。"

    template = """
<!doctype html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>{{ username }} · 3proxy 管理面板</title>
""" + base_style() + """
</head>
<body>
<div class="shell">
""" + HEADER + """
<main class="main">
{% with messages = get_flashed_messages(with_categories=true) %}
    {% for category, message in messages %}
        <div class="flash {{ category }}">{{ message }}</div>
    {% endfor %}
{% endwith %}

<div class="kpis">
    <div class="metric">
        <div class="label"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-chart"/></svg>本月流量</div>
        <div class="value">{{ month_total|bytes }}</div>
        <div class="extra">占全站 {{ share }}%</div>
        <div class="bar"><i style="width:{{ share|int }}%"></i></div>
    </div>
    <div class="metric">
        <div class="label"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-activity"/></svg>今日流量</div>
        <div class="value">{{ today_total|bytes }}</div>
        <div class="extra">{{ username }} · 时区 {{ timezone }}</div>
        <div class="bar"><i style="width:{{ today_bar }}%"></i></div>
    </div>
    <div class="metric">
        <div class="label"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-server"/></svg>累计流量</div>
        <div class="value">{{ (total_download + total_upload)|bytes }}</div>
        <div class="extra">↓ {{ total_download|bytes }} · ↑ {{ total_upload|bytes }}</div>
        <div class="updown">
            <i class="down" style="width:{{ down_share }}%"></i>
            <i class="up" style="width:{{ up_share }}%"></i>
        </div>
    </div>
    <div class="metric">
        <div class="label"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-users"/></svg>峰值时段</div>
        <div class="value mono">{{ "%02d:00"|format(peak_hour.hour) }}</div>
        <div class="extra">{% if peak_hour.total %}最忙小时占近 30 天 {{ peak_pct }}% · {{ peak_hour.total|bytes }}{% else %}近 30 天暂无流量{% endif %}</div>
        <div class="bar"><i style="width:{{ peak_pct }}%"></i></div>
    </div>
</div>

<p class="traffic-summary">{{ summary }}</p>

<div class="chart-grid">
    <div class="tile span-2">
        <div class="tile-h">
            <h3>时段热力</h3>
            <span class="hint">近 7 日每小时 · 越深越多 · 描边格是此刻</span>
        </div>
        <div class="heat-wrap"><div class="heat">
            <span></span>
            {% for h in range(24) %}<span class="h">{{ h if h % 2 == 0 else "" }}</span>{% endfor %}
            {% for day in heat_days %}
            <span class="d">{{ day.label }}</span>
            {% for cell in day.cells %}
            <span class="heat-cell l{{ cell.level }}{{ ' peak' if cell.peak else '' }}{{ ' now' if cell.now else '' }}"
                  title="{{ cell.title }}"></span>
            {% endfor %}
            {% endfor %}
        </div></div>
        <div class="heat-legend">
            <span>低</span>
            {% for level in range(1, 6) %}<b class="heat-swatch l{{ level }}"></b>{% endfor %}
            <span>高{% if heat_peak %}（峰值约 {{ heat_peak|bytes }}/小时）{% endif %} · 描边=此刻</span>
        </div>
    </div>
    <div class="tile">
        <div class="tile-h">
            <h3>作息曲线</h3>
            <span class="hint">近 30 天压成一天</span>
        </div>
        <div class="hour-profile">
            {% for hour in hours %}
            <div class="hour-col {{ 'peak' if hour.is_peak else '' }}"
                 title="{{ "%02d:00"|format(hour.hour) }} · {{ hour.total|bytes }}">
                <span class="bar" style="height:{{ hour.px }}px"></span>
                <span class="lbl">{% if hour.hour % 3 == 0 %}{{ hour.hour }}{% endif %}</span>
            </div>
            {% endfor %}
        </div>
    </div>
</div>

<div class="chart-grid">
    <div class="tile span-2">
        <div class="tile-h">
            <h3>增量趋势</h3>
            <span class="hint">灰=上传 · 蓝=下载 · 红点峰值</span>
        </div>
        {{ trend_svg|safe }}
        {% if trend_note %}<p class="trend-note">{{ trend_note }}</p>{% endif %}
    </div>
    <div class="tile">
        <div class="tile-h">
            <h3>按日用量</h3>
            <span class="hint">近 30 天 · 灰上传 蓝下载</span>
        </div>
        <div class="day-cols compact">
            {% for day in days %}
            <div class="day-col" title="{{ day.date }}  ↓ {{ day.download|bytes }}  ↑ {{ day.upload|bytes }}">
                <span class="amt">{% if day.is_busy %}{{ day.total|bytes }}{% endif %}</span>
                {% if day.pct_total %}
                <span class="stack-bar" style="height:{{ day.pct_total }}%">
                    <i class="up" style="height:{{ day.pct_up }}%"></i>
                    <i class="down" style="height:{{ day.pct_down }}%"></i>
                </span>
                {% else %}
                <span class="stack-bar" style="height:2px"></span>
                {% endif %}
                <span class="lbl">{% if loop.index0 % 5 == 0 or loop.last %}{{ day.date[5:] }}{% endif %}</span>
            </div>
            {% endfor %}
        </div>
    </div>
</div>

<div class="traffic-board">
    <div class="tile">
        <div class="tile-h">
            <h3>站点构成</h3>
            <span class="hint">Top 5 + 其他 · 按根域名合并</span>
        </div>
        {% if mix %}
        <div class="traffic-mix">
            {{ mix_svg|safe }}
            <div class="mix-legend">
                {% for item in mix %}
                <span><i class="mix-swatch s{{ item.slot }}"></i><b>{{ item.label }}</b><em>{{ item.total|bytes }} · {{ item.pct }}%</em></span>
                {% endfor %}
            </div>
        </div>
        {% else %}
        <div class="chart-empty"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-chart"/></svg><span>还没有站点记录</span></div>
        {% endif %}
        {% if top_sites %}
        <div class="site-bars" style="margin-top:14px">
            {% for item in top_sites %}
            <div class="site-bar-row">
                <span class="dest-host">{{ item.site }}</span>
                <span class="track"><i class="fill" style="width:{{ item.pct }}%"></i></span>
                <em class="mono" style="font-style:normal">{{ item.total|bytes }}</em>
            </div>
            {% endfor %}
        </div>
        {% endif %}
    </div>
    <div class="tile">
        <div class="tile-h">
            <h3>客户端</h3>
            <span class="hint">按流量排序 · 绿框为在线</span>
        </div>
        {% if client_cards %}
        <div class="client-cards">
            {% for item in client_cards %}
            <div class="client-card {{ 'on' if item.online else '' }}">
                <div class="ip">{{ item.ip }}</div>
                <div class="meta">{{ item.hits }} 次 · {{ item.total|bytes }}</div>
                <div class="meta">最近 {{ item.last }}</div>
            </div>
            {% endfor %}
        </div>
        {% else %}
        <div class="chart-empty"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-users"/></svg><span>还没有客户端记录</span></div>
        {% endif %}
        <div class="traffic-insights" style="grid-template-columns:1fr 1fr;margin-top:14px;margin-bottom:0">
            <div class="tile traffic-stat">
                <div class="label">白天 / 夜间</div>
                <div class="value">{{ day_night_text }}</div>
                <div class="track"><i class="fill" style="width:{{ day_share }}%"></i></div>
                <div class="hint">白天按 07:00–23:00 计</div>
            </div>
            <div class="tile traffic-stat">
                <div class="label">工作日 / 周末</div>
                <div class="value">{{ week_text }}</div>
                <div class="track"><i class="fill" style="width:{{ week_share }}%"></i></div>
                <div class="hint">近 30 天</div>
            </div>
        </div>
    </div>
</div>

<div class="detail-grid">
    <section class="section" style="margin-top:0">
        <div class="section-h">
            <div>
                <h2>目标站点分析</h2>
                <p class="hint">按流量排序的 Top 15 目标（域名或地址）。</p>
            </div>
        </div>
        {% if sites %}
        <div class="dest-wrap">
            <table class="dest-table">
                <thead>
                <tr><th>目标</th><th class="num">次数</th><th class="num">下载</th><th class="num">上传</th><th class="num">合计</th><th>最近</th></tr>
                </thead>
                <tbody>
                {% for item in sites %}
                <tr>
                    <td class="dest-host">{{ item.site }}</td>
                    <td class="num">{{ item.hits }}</td>
                    <td class="num">{{ item.download|bytes }}</td>
                    <td class="num">{{ item.upload|bytes }}</td>
                    <td class="num">{{ item.total|bytes }}</td>
                    <td class="mono">{{ item.last }}</td>
                </tr>
                {% endfor %}
                </tbody>
            </table>
        </div>
        {% else %}
            <div class="empty">暂无站点记录。</div>
        {% endif %}
    </section>

    <section class="section" style="margin-top:0">
        <div class="section-h">
            <div>
                <h2>客户端 IP 分析</h2>
                <p class="hint">按流量排序的 Top 10 来源。</p>
            </div>
        </div>
        {% if ips %}
        <div class="dest-wrap">
            <table class="dest-table">
                <thead>
                <tr><th>客户端 IP</th><th class="num">次数</th><th class="num">流量</th><th>最近</th></tr>
                </thead>
                <tbody>
                {% for item in ips %}
                <tr>
                    <td class="dest-host mono">{{ item.ip }}</td>
                    <td class="num">{{ item.hits }}</td>
                    <td class="num">{{ item.total|bytes }}</td>
                    <td class="mono">{{ item.last }}</td>
                </tr>
                {% endfor %}
                </tbody>
            </table>
        </div>
        {% else %}
            <div class="empty">暂无来源记录。</div>
        {% endif %}
    </section>
</div>

<section class="section">
    <div class="section-h">
        <div>
            <h2>最近连接</h2>
            <p class="hint">最近 30 条已完成的代理连接。</p>
        </div>
    </div>
    {% if recent %}
    <div class="table-wrap">
        <table>
            <thead>
            <tr>
                <th>时间</th>
                <th>客户端 IP</th>
                <th>目标地址</th>
                <th>下载 / 上传</th>
            </tr>
            </thead>
            <tbody>
            {% for item in recent %}
            <tr>
                <td class="mono">{{ item.time }}</td>
                <td class="mono">{{ item.ip }}</td>
                <td class="mono">{{ item.target }}</td>
                <td class="num">
                    ↓ {{ item.download|bytes }}
                    <div class="user-note">↑ {{ item.upload|bytes }}</div>
                </td>
            </tr>
            {% endfor %}
            </tbody>
        </table>
    </div>
    {% else %}
        <div class="empty">暂无流量记录。</div>
    {% endif %}
</section>

<section class="section">
    <div class="section-h">
        <div>
            <h2>用户操作</h2>
            <p class="hint">改动立即写入 3proxy 配置并生效；流量统计不会被删除。</p>
        </div>
        <a class="btn ghost" href="{{ url_for('index') }}">← 返回总览</a>
    </div>
    <div class="form-body">
        <div class="ops" style="justify-content:flex-start;margin-bottom:16px">
            <button class="btn" type="button" data-username="{{ username|e }}" onclick="copyProxy(this.dataset.username,'socks5')">复制 SOCKS5 连接</button>
            {% if http_port %}
            <button class="btn" type="button" data-username="{{ username|e }}" onclick="copyProxy(this.dataset.username,'http')">复制 HTTP 连接</button>
            {% endif %}
            <button class="btn" type="button" onclick="location.href='{{ url_for('export_user_csv', username=username) }}'">导出 CSV</button>
            <form method="post" action="{{ url_for('toggle_user', username=username) }}" style="display:inline">
                <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
                <input type="hidden" name="next" value="/users/{{ username }}">
                <button class="btn" type="submit">{{ "启用" if not enabled else "禁用" }}</button>
            </form>
            <form method="post" action="{{ url_for('delete_user', username=username) }}" style="display:inline"
                  data-username="{{ username|e }}" onsubmit="return confirm('确定永久删除用户 '+this.dataset.username+'？\\n该用户的流量统计会保留，但账号将从 3proxy 移除。')">
                <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
                <input type="hidden" name="next" value="{{ url_for('index') }}">
                <button class="btn bad" type="submit">删除用户</button>
            </form>
        </div>
        <form class="form-grid" method="post" action="{{ url_for('change_password', username=username) }}">
            <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
            <input type="hidden" name="next" value="/users/{{ username }}">
            <div class="field">
                <label>新密码</label>
                <input class="input" name="password" type="password" minlength="4" maxlength="64"
                       autocomplete="new-password" placeholder="至少 4 位" required>
            </div>
            <div class="field">
                <label>保存</label>
                <button class="btn primary" type="submit">保存密码</button>
            </div>
        </form>
    </div>
</section>

<footer class="footer">3proxy Panel · 私人管理</footer>
</main>
</div>
</body>
</html>
"""

    return render_template_string(
        template,
        username=username,
        enabled=bool(user["enabled"]),
        days=days,
        hours=hours,
        peak_hour=peak_hour,
        sites=sites,
        ips=ips,
        recent=recent,
        today_total=today_total,
        month_total=month_total,
        total_download=total_download,
        total_upload=total_upload,
        share=share,
        # 本次新增的分析台数据
        summary=summary,
        down_share=down_share,
        up_share=up_share,
        today_bar=today_bar,
        peak_pct=peak_pct,
        heat_days=heat_days,
        heat_peak=heat_peak,
        trend_svg=trend_svg,
        trend_note=trend_note,
        mix=mix,
        mix_svg=mix_svg,
        top_sites=top_sites,
        client_cards=client_cards,
        day_share=day_share,
        day_night_text=day_night_text,
        week_share=week_share,
        week_text=week_text,
        csrf_token=CSRF_TOKEN,
        timezone=TZ_NAME,
    )


init_db()
import_users_from_config()
upgrade_logformat()
parse_log_incrementally()

"""§11.3: ephemeral loopback viewer. Bind 127.0.0.1:0, token path, Host check, POST-only
shutdown, escape all content, no-store, nosniff, exact Content-Length, in-memory HTML.

The page is a single self-contained screening sheet: no external requests, no templates on
disk. Fonts are subset woff2 files from the package data, inlined as data URIs; the layout
falls back to system fonts if those files are absent.
"""
from __future__ import annotations

import base64
import html
import json
import secrets
import sys
import threading
import time
import urllib.parse
import webbrowser
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import report

_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}
_FONT_DIR = Path(__file__).with_name("data") / "fonts"

_FILTER_LABELS = {
    "empty_title": "empty title",
    "short_abstract": "short abstract",
    "bad_year": "bad year",
    "too_old": "too old",
    "retracted": "retracted",
    "non_english": "not in English",
    "non_research": "not a research article",
    "not_oa": "no open access route",
}

_BIND_LABELS = {"abs": "absolute similarity floor", "modz": "robust z floor", "iqr": "IQR fence"}


def _esc(x) -> str:
    return html.escape(str(x if x is not None else ""), quote=True)


def _safe_href(url) -> str:
    u = str(url or "")
    return u if u.startswith(("http://", "https://")) else "#"


def _clamp01(x) -> float:
    try:
        return max(0.0, min(1.0, float(x)))
    except (TypeError, ValueError):
        return 0.0


def _pct(x) -> str:
    return f"{round(_clamp01(x) * 100, 2)}%"


def _num(v, nd=3) -> str:
    try:
        return f"{float(v):.{nd}f}"
    except (TypeError, ValueError):
        return "n/a"


@lru_cache(maxsize=1)
def _font_css() -> str:
    faces = []
    for family, filename, weight, stretch in (
        ("Archivo", "archivo-latin.woff2", "400 900", "62% 125%"),
        ("JetBrains Mono", "jetbrains-mono-latin.woff2", "400 700", None),
    ):
        try:
            raw = (_FONT_DIR / filename).read_bytes()
        except OSError:
            continue
        b64 = base64.b64encode(raw).decode("ascii")
        stretch_css = f"font-stretch: {stretch};" if stretch else ""
        faces.append(
            "@font-face{font-family:'%s';font-style:normal;font-weight:%s;%s"
            "font-display:swap;src:url(data:font/woff2;base64,%s) format('woff2');}"
            % (family, weight, stretch_css, b64))
    return "".join(faces)


_CSS = r"""
:root{
  --ground:#ECEDE8; --sheet:#F6F6F1; --ink:#12171A; --muted:#525E66;
  --line:rgba(18,23,26,.16); --line-strong:rgba(18,23,26,.42);
  --accent:#1D46D8; --accent-ink:#F6F6F1; --signal:#B8300F;
  --wash:rgba(29,70,216,.08); --signal-wash:rgba(184,48,15,.10);
  --f-text:'Archivo',system-ui,-apple-system,'Segoe UI',sans-serif;
  --f-mono:'JetBrains Mono',ui-monospace,'SF Mono',Menlo,monospace;
  --pad:clamp(18px,4vw,56px);
  --ease:cubic-bezier(.16,.84,.44,1);
  --r:2px;
}
@media (prefers-color-scheme:dark){
  :root{
    --ground:#0B0E10; --sheet:#11161A; --ink:#EAEDE7; --muted:#A0ACAE;
    --line:rgba(234,237,231,.16); --line-strong:rgba(234,237,231,.38);
    --accent:#8FA8FF; --accent-ink:#0B0E10; --signal:#FF8266;
    --wash:rgba(143,168,255,.12); --signal-wash:rgba(255,130,102,.14);
  }
}
*,*::before,*::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;text-size-adjust:100%}
body{margin:0;background:var(--ground);color:var(--ink);font-family:var(--f-text);
  font-size:clamp(1rem,.96rem + .15vw,1.0625rem);line-height:1.5;
  -webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
::selection{background:var(--accent);color:var(--accent-ink)}
img,svg{display:block;max-width:100%}
a{color:inherit}
button{font:inherit;color:inherit}
h1,h2,h3,p,ol,ul,dl,dd,figure{margin:0;padding:0}
ol,ul{list-style:none}
:where(a,button):focus-visible{outline:2px solid var(--accent);outline-offset:3px;border-radius:var(--r)}
.skip{position:fixed;left:12px;top:-64px;z-index:30;background:var(--ink);color:var(--ground);
  padding:10px 16px;font-family:var(--f-mono);font-size:.8rem;text-decoration:none;border-radius:var(--r);
  transition:top .2s var(--ease)}
.skip:focus{top:12px}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.wrap{max-width:1320px;margin:0 auto;padding-inline:var(--pad)}

/* masthead */
.top{border-bottom:1px solid var(--line-strong);margin-bottom:0}
.top__in{display:flex;flex-wrap:wrap;align-items:baseline;gap:8px 28px;padding-block:16px 14px}
.brand{font-family:var(--f-mono);font-weight:700;font-size:.95rem;letter-spacing:-.01em}
.brand i{font-style:normal;color:var(--accent)}
.top__mid{font-size:.82rem;color:var(--muted)}
.top__meta{margin-left:auto;display:flex;gap:20px;font-family:var(--f-mono);font-size:.72rem;
  letter-spacing:.04em;text-transform:uppercase;color:var(--muted)}
.top__meta b{color:var(--ink);font-weight:500}

/* hero */
.hero{padding-block:clamp(36px,6vw,84px) clamp(28px,4vw,56px);display:grid;
  grid-template-columns:minmax(0,8.4fr) minmax(0,3.6fr);gap:24px clamp(24px,4vw,64px);align-items:end}
.kicker{font-family:var(--f-mono);font-size:.74rem;letter-spacing:.08em;text-transform:uppercase;
  color:var(--accent);margin-bottom:clamp(14px,2vw,24px);display:flex;align-items:center;gap:12px}
.kicker::before{content:"";width:34px;height:1px;background:currentColor}
.hero h1{font-family:var(--f-text);font-variation-settings:'wdth' 86,'wght' 780;
  font-size:clamp(2.55rem,1.1rem + 5.4vw,6.1rem);line-height:.93;letter-spacing:-.035em;
  text-wrap:balance;margin-left:-.03em;overflow-wrap:anywhere}
.lede{margin-top:clamp(18px,2.4vw,30px);max-width:44rem;color:var(--muted);
  font-size:clamp(1rem,.95rem + .3vw,1.18rem);line-height:1.48}
.lede b{color:var(--ink);font-weight:600}
.facts{border-top:1px solid var(--line-strong);padding-top:12px;display:grid;gap:10px}
.facts div{display:flex;justify-content:space-between;gap:16px;border-bottom:1px solid var(--line);
  padding-bottom:9px}
.facts dt{font-family:var(--f-mono);font-size:.7rem;letter-spacing:.06em;text-transform:uppercase;
  color:var(--muted)}
.facts dd{font-family:var(--f-mono);font-size:.8rem;font-variant-numeric:tabular-nums;text-align:right}
.facts dd.hot{color:var(--accent);font-weight:600}

/* section frame */
.block{padding-block:clamp(30px,4.4vw,62px);border-top:1px solid var(--line-strong)}
.block__head{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;
  gap:8px 24px;margin-bottom:clamp(20px,3vw,36px)}
.block__head h2{font-variation-settings:'wdth' 92,'wght' 640;font-size:clamp(1.45rem,1.1rem + 1.3vw,2.3rem);
  letter-spacing:-.025em;line-height:1.02;text-wrap:balance}
.block__head p{color:var(--muted);font-size:.9rem;max-width:34rem}

/* rail */
.rail{position:relative;background:var(--sheet);border:1px solid var(--line);border-radius:var(--r);
  padding:clamp(20px,3vw,38px) clamp(16px,3.4vw,44px) clamp(14px,2vw,22px);overflow:clip}
.rail__legend{display:flex;flex-wrap:wrap;gap:8px 22px;font-family:var(--f-mono);font-size:.72rem;
  color:var(--muted);letter-spacing:.03em}
.rail__legend span{display:inline-flex;align-items:center;gap:8px}
.dot{width:9px;height:9px;border-radius:50%;background:var(--accent);display:inline-block}
.line{width:2px;height:12px;background:var(--signal);display:inline-block}
.rail__plot{position:relative;height:clamp(150px,15vw,196px);margin:26px 22px 0;container-type:inline-size}
.rail__track{position:absolute;left:0;right:0;bottom:34px;height:2px;background:var(--line-strong)}
.rail__kept{position:absolute;top:8px;bottom:34px;right:0;left:var(--gate,50%);background:var(--wash)}
.rail__scan{position:absolute;top:2px;bottom:34px;left:0;width:72px;
  background:linear-gradient(90deg,transparent,var(--accent) 45%,var(--accent) 55%,transparent);opacity:.16;
  animation:scan 7.5s linear infinite;pointer-events:none}
@keyframes scan{from{transform:translateX(-110cqw)}to{transform:translateX(112cqw)}}
.rail__gate{position:absolute;top:0;bottom:34px;left:var(--gate,50%);width:2px;background:var(--signal)}
.rail__gate::after{content:"";position:absolute;top:0;left:-7px;bottom:0;width:16px;
  background:var(--signal-wash)}
.rail__gate-tag{position:absolute;top:-19px;left:0;transform:translateX(-50%);white-space:nowrap;
  font-family:var(--f-mono);font-size:.72rem;font-weight:600;color:var(--signal);
  font-variant-numeric:tabular-nums}
.rail__tick{position:absolute;bottom:20px;left:var(--x);transform:translateX(-50%);
  font-family:var(--f-mono);font-size:.68rem;color:var(--muted);font-variant-numeric:tabular-nums}
.rail__tick::before{content:"";position:absolute;left:50%;bottom:-8px;width:1px;height:6px;background:var(--line-strong)}
.rail__mark{position:absolute;bottom:34px;left:var(--x);transform:translate(-50%,50%);width:14px;height:14px;
  border-radius:50%;background:var(--accent);border:2px solid var(--sheet);
  box-shadow:0 0 0 1px var(--accent);transition:transform .35s var(--ease),background .25s,box-shadow .25s;
  z-index:2}
.rail__mark.is-on{transform:translate(-50%,50%) scale(1.45);box-shadow:0 0 0 1px var(--accent),0 0 0 7px var(--wash);z-index:3}
.rail__n{position:absolute;bottom:calc(20px + var(--lane,0) * 16px);left:50%;transform:translateX(-50%);
  font-family:var(--f-mono);font-size:.7rem;font-weight:600;color:var(--ink);
  font-variant-numeric:tabular-nums;white-space:nowrap}
.rail__empty{position:absolute;left:0;right:0;bottom:52px;font-size:.92rem;color:var(--muted)}
.rail__foot{display:flex;flex-wrap:wrap;justify-content:space-between;gap:6px 24px;margin-top:12px;
  padding-top:12px;border-top:1px solid var(--line);font-family:var(--f-mono);font-size:.7rem;
  color:var(--muted);letter-spacing:.03em}

/* funnel */
.funnel{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));border-top:1px solid var(--line-strong);
  border-bottom:1px solid var(--line-strong)}
.stage{padding:18px 16px 20px 0;position:relative;min-width:0}
.stage + .stage{padding-left:16px;border-left:1px solid var(--line)}
.stage__num{display:block;font-variation-settings:'wdth' 80,'wght' 760;font-size:clamp(2rem,1.4rem + 2vw,3.4rem);
  line-height:.9;letter-spacing:-.04em;font-variant-numeric:tabular-nums}
.stage--drop .stage__num{color:var(--muted)}
.stage--final .stage__num{color:var(--accent)}
.stage__label{display:block;margin-top:10px;font-size:.86rem;font-weight:560}
.stage__delta{display:block;margin-top:2px;font-family:var(--f-mono);font-size:.7rem;color:var(--muted);
  line-height:1.35;overflow-wrap:anywhere}
.stage--drop .stage__delta{color:var(--signal)}
.notes{display:flex;flex-wrap:wrap;gap:8px;margin-top:18px;align-items:center}
.notes__label{font-family:var(--f-mono);font-size:.7rem;letter-spacing:.06em;text-transform:uppercase;
  color:var(--muted);margin-right:4px}
.tag{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line-strong);
  border-radius:var(--r);padding:4px 9px;font-family:var(--f-mono);font-size:.72rem;color:var(--ink)}
.tag b{font-weight:600;color:var(--signal)}

/* policy */
.policy{display:grid;grid-template-columns:minmax(0,7fr) minmax(0,5fr);gap:clamp(24px,4vw,72px);align-items:stretch}
.ptable{width:100%;border-collapse:collapse}
.ptable th,.ptable td{text-align:left;vertical-align:top;padding:11px 0;border-bottom:1px solid var(--line)}
.ptable th{font-family:var(--f-mono);font-size:.72rem;font-weight:500;letter-spacing:.04em;
  text-transform:uppercase;color:var(--muted);width:36%}
.ptable td.val{font-family:var(--f-mono);font-size:.86rem;font-variant-numeric:tabular-nums;white-space:nowrap;
  padding-right:18px;font-weight:600}
.ptable td.val.is-bind{color:var(--signal)}
.ptable td.why{color:var(--muted);font-size:.86rem;line-height:1.4}
.side{display:flex;flex-direction:column;justify-content:space-between;gap:clamp(22px,3vw,34px);min-width:0}
.state{display:grid}
.state div{display:flex;justify-content:space-between;gap:14px;border-bottom:1px solid var(--line);padding:8px 0;
  font-size:.86rem}
.state div:first-child{border-top:1px solid var(--line)}
.state dt{color:var(--muted)}
.state dd{font-family:var(--f-mono);font-size:.78rem;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.side h3{font-family:var(--f-mono);font-size:.72rem;font-weight:500;letter-spacing:.06em;
  text-transform:uppercase;color:var(--muted);margin-bottom:12px}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip-static{border:1px solid var(--accent);color:var(--accent);border-radius:var(--r);
  padding:6px 11px;font-family:var(--f-mono);font-size:.78rem}
.meter + .meter{margin-top:14px}
.meter__head{display:flex;justify-content:space-between;font-size:.86rem;margin-bottom:6px}
.meter__head b{font-family:var(--f-mono);font-weight:500;font-variant-numeric:tabular-nums}
.meter__track{height:2px;background:var(--line);position:relative}
.meter__fill{position:absolute;left:0;top:0;bottom:0;width:var(--w);background:var(--ink)}
.meter--rel .meter__fill{background:var(--accent)}
.side__note{color:var(--muted);font-size:.85rem;line-height:1.45}

/* results */
.results{border-top:1px solid var(--line-strong)}
.row{display:grid;grid-template-columns:64px minmax(0,1fr) auto;gap:clamp(12px,2.4vw,34px);
  padding-block:clamp(20px,2.8vw,34px);border-bottom:1px solid var(--line);align-items:start;
  transition:background .3s}
.row.is-on{background:var(--wash)}
.row__rank{font-variant-numeric:tabular-nums;font-variation-settings:'wdth' 78,'wght' 720;
  font-size:clamp(1.9rem,1.4rem + 1.5vw,2.9rem);line-height:.9;letter-spacing:-.03em;
  padding-left:10px;transition:translate .35s var(--ease),color .25s}
.row.is-on .row__rank{translate:6px 0;color:var(--accent)}
.row__title{font-variation-settings:'wdth' 94,'wght' 620;font-size:clamp(1.16rem,1rem + .7vw,1.55rem);
  line-height:1.16;letter-spacing:-.018em;text-wrap:balance;overflow-wrap:anywhere}
.title-link{text-decoration:underline;text-decoration-color:var(--line-strong);text-decoration-thickness:1px;
  text-underline-offset:.18em;display:inline-block;
  transition:translate .35s var(--ease),text-decoration-color .25s,color .25s}
@media (hover:hover){
  .title-link:hover{translate:7px 0;text-decoration-color:var(--accent);color:var(--accent)}
}
.title-link:focus-visible{translate:7px 0;text-decoration-color:var(--accent);color:var(--accent)}
.row__meta{display:flex;flex-wrap:wrap;gap:2px 0;margin-top:9px;color:var(--muted);font-size:.86rem}
.row__meta span + span::before{content:"\00B7";margin-inline:8px;color:var(--line-strong)}
.row__meta span{overflow-wrap:anywhere}
.row__stats{display:flex;flex-wrap:wrap;gap:10px 26px;margin-top:14px}
.row__stats div{display:flex;align-items:baseline;gap:8px}
.row__stats dt{font-family:var(--f-mono);font-size:.68rem;letter-spacing:.05em;text-transform:uppercase;color:var(--muted)}
.row__stats dd{font-family:var(--f-mono);font-size:.86rem;font-weight:600;font-variant-numeric:tabular-nums}
.row__stats div:first-child dd{color:var(--accent)}
.row__side{display:flex;flex-direction:column;align-items:flex-end;gap:10px;padding-right:2px}
.chip{display:inline-flex;align-items:center;gap:7px;border:1px solid var(--line-strong);
  border-radius:var(--r);padding:8px 13px;min-height:36px;text-decoration:none;
  font-family:var(--f-mono);font-size:.74rem;letter-spacing:.03em;white-space:nowrap;
  transition:background .28s var(--ease),color .28s var(--ease),border-color .28s}
.chip__a{display:inline-block;transition:translate .3s var(--ease)}
@media (hover:hover){
  .chip:hover{background:var(--ink);color:var(--ground);border-color:var(--ink)}
  .chip:hover .chip__a{translate:3px -3px}
}
.chip:focus-visible{background:var(--ink);color:var(--ground);border-color:var(--ink)}
.chip:focus-visible .chip__a{translate:3px -3px}
.chip:active{translate:0 1px}
.empty{border:1px dashed var(--line-strong);border-radius:var(--r);padding:34px 24px;
  color:var(--muted);max-width:52rem}
.empty b{color:var(--ink);display:block;font-size:1.15rem;margin-bottom:6px;font-weight:600}

/* footer */
.foot{border-top:1px solid var(--line-strong);padding-block:clamp(26px,3.4vw,46px) clamp(34px,4vw,58px)}
.titleblock{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));border:1px solid var(--line-strong);
  border-bottom:none;border-radius:var(--r) var(--r) 0 0}
.cell{padding:12px 14px 14px;border-right:1px solid var(--line);border-bottom:1px solid var(--line);min-width:0}
.cell:nth-child(4),.cell:nth-child(6){border-right:none}
.cell dt{font-family:var(--f-mono);font-size:.66rem;letter-spacing:.06em;text-transform:uppercase;
  color:var(--muted);margin-bottom:5px}
.cell dd{font-family:var(--f-mono);font-size:.78rem;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.c3{grid-column:span 3}
.c6{grid-column:span 6}
.c12{grid-column:span 12;border-right:none}
.foot__action{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;
  gap:14px 24px;padding:14px 16px;border:1px solid var(--line-strong);border-top:none;
  border-radius:0 0 var(--r) var(--r)}
.foot__action p{color:var(--muted);font-size:.86rem;max-width:38rem}
.btn{position:relative;display:inline-flex;align-items:center;gap:10px;min-height:44px;padding:11px 20px;
  border:1px solid var(--ink);border-radius:var(--r);background:var(--ink);color:var(--ground);
  font-family:var(--f-mono);font-size:.78rem;font-weight:600;letter-spacing:.04em;text-transform:uppercase;
  cursor:pointer;overflow:clip;isolation:isolate;
  transition:background .3s var(--ease),color .3s var(--ease),border-color .3s var(--ease)}
.btn__a{display:inline-block;transition:translate .3s var(--ease)}
.btn__fill{position:absolute;inset:0;z-index:-1;background:var(--accent);
  transform:translateY(101%);transition:transform .4s var(--ease)}
@media (hover:hover){
  .btn:hover{border-color:var(--accent)}
  .btn:hover .btn__fill{transform:translateY(0)}
  .btn:hover .btn__a{translate:4px 0}
}
.btn:focus-visible{border-color:var(--accent)}
.btn:focus-visible .btn__fill{transform:translateY(0)}
.btn:focus-visible .btn__a{translate:4px 0}
.btn:active{translate:0 1px}
.btn:disabled{cursor:default;background:var(--ground);color:var(--ink);border-color:var(--line-strong)}
.btn:disabled .btn__fill{display:none}

/* intro */
.rise{animation:rise .8s var(--ease) both;animation-delay:calc(var(--i,0) * 80ms)}
@keyframes rise{from{opacity:0;translate:0 14px}to{opacity:1;translate:0 0}}

@media (max-width:1000px){
  .hero{grid-template-columns:minmax(0,1fr);align-items:start}
  .facts{max-width:30rem}
  .funnel{grid-template-columns:repeat(3,minmax(0,1fr))}
  .stage:nth-child(4){border-left:none;padding-left:0}
  .stage:nth-child(n+4){border-top:1px solid var(--line)}
  .policy{grid-template-columns:minmax(0,1fr)}
  .side{justify-content:flex-start}
  .c3{grid-column:span 6}
  .c6{grid-column:span 6}
  .cell:nth-child(4),.cell:nth-child(6){border-right:1px solid var(--line)}
  .cell:nth-child(2n){border-right:none}
}
@media (max-width:680px){
  .top__meta{display:none}
  .funnel{grid-template-columns:repeat(2,minmax(0,1fr))}
  .stage{padding:16px 12px 18px 0}
  .stage:nth-child(2n){border-left:1px solid var(--line);padding-left:14px}
  .stage:nth-child(odd){border-left:none;padding-left:0}
  .stage:nth-child(n+3){border-top:1px solid var(--line)}
  .stage:nth-child(3){border-left:none;padding-left:0}
  .rail{padding-inline:14px}
  .rail__plot{margin-inline:12px;height:156px}
  .rail__tick.quarter{display:none}
  .rail__n{display:none}
  .rail__scan{width:40px}
  .rail__mark{width:12px;height:12px;bottom:calc(34px + var(--mlane,0) * 14px)}
  .rail__mark.is-on{transform:translate(-50%,50%) scale(1.3)}
  .rail__mark.is-on .rail__n{display:block;bottom:17px;padding:2px 6px;border-radius:3px;
    background:var(--accent);color:var(--accent-ink);line-height:1.2;font-size:.68rem}
  .rail__gate-tag{font-size:.66rem;top:-17px}
  .row{grid-template-columns:38px minmax(0,1fr);gap:12px}
  .row__rank{padding-left:4px}
  .row__side{grid-column:2;flex-direction:row;align-items:center;justify-content:flex-start;padding-top:2px}
  .row__stats{gap:8px 18px}
  .c3,.c6{grid-column:span 12;border-right:none}
  .c6{border-bottom:1px solid var(--line)}
}
@media (prefers-reduced-motion:reduce){
  *,*::before,*::after{animation:none !important;transition:none !important}
  .rail__scan{display:none}
}
"""

_JS = r"""
(function () {
  var token = __TOKEN__;
  var rows = Array.prototype.slice.call(document.querySelectorAll(".row[data-rank]"));
  function setOn(n, on) {
    rows.forEach(function (r) { if (r.getAttribute("data-rank") === n) r.classList.toggle("is-on", on); });
    var marks = document.querySelectorAll('.rail__mark[data-mark="' + n + '"]');
    marks.forEach(function (m) { m.classList.toggle("is-on", on); });
  }
  rows.forEach(function (row) {
    var n = row.getAttribute("data-rank");
    row.addEventListener("pointerenter", function () { setOn(n, true); });
    row.addEventListener("pointerleave", function () { setOn(n, false); });
    row.addEventListener("focusin", function () { setOn(n, true); });
    row.addEventListener("focusout", function () { setOn(n, false); });
  });
  var btn = document.getElementById("close-btn");
  var note = document.getElementById("close-note");
  if (btn) {
    btn.addEventListener("click", function () {
      btn.disabled = true;
      fetch("/" + encodeURIComponent(token) + "/shutdown", { method: "POST" })
        .then(function () { if (note) note.textContent = "Server closed. You can close this tab."; })
        .catch(function () { if (note) note.textContent = "Server closed. You can close this tab."; });
    });
  }
})();
"""


def _sources_text(sources: dict) -> str:
    parts = []
    for name, info in (sources or {}).items():
        if not isinstance(info, dict):
            continue
        if info.get("error") and not info.get("returned"):
            parts.append(f"{name}: error")
        else:
            parts.append(f"{name} {info.get('returned', 0)}")
    return ", ".join(parts) if parts else "none"


def _returned_total(sources: dict) -> int:
    total = 0
    for info in (sources or {}).values():
        if isinstance(info, dict):
            try:
                total += max(0, int(info.get("returned", 0) or 0))
            except (TypeError, ValueError):
                pass
    return total


def _delta_text(count: int, filters: dict | None = None) -> str:
    if filters:
        bits = [f"{_FILTER_LABELS.get(k, k.replace('_', ' '))} {v}" for k, v in filters.items() if v]
        return ("-" + ", ".join(bits)) if bits else "nothing dropped"
    if count:
        return f"-{count}"
    return "none dropped"


def _paper_row(i: int, p: dict) -> str:
    title = p.get("title") or "Untitled record"
    doi = p.get("doi")
    primary = p.get("pdf_url") or p.get("url") or (f"https://doi.org/{doi}" if doi else "")
    year = _esc(p.get("year") or "n.d.")
    venue = _esc(p.get("venue") or "venue not listed")
    source = _esc(p.get("source") or "source unknown")
    cites = "citations unknown" if p.get("citations") is None else f"{_esc(p['citations'])} citations"
    hits = _esc(p.get("anchor_hits"))
    if primary:
        title_html = (f'<a class="title-link" href="{_esc(_safe_href(primary))}" target="_blank" '
                      f'rel="noopener noreferrer">{_esc(title)}</a>')
    else:
        title_html = f"<span>{_esc(title)}</span>"
    chips = []
    if p.get("pdf_url"):
        chips.append(("https://", p["pdf_url"], "PDF", f"PDF of {title}, opens in a new tab"))
    if doi:
        chips.append(("doi", f"https://doi.org/{urllib.parse.quote(str(doi), safe='/')}", "DOI",
                      f"DOI {doi}, opens in a new tab"))
    elif p.get("url"):
        chips.append(("https://", p["url"], "Source", f"Source page for {title}, opens in a new tab"))
    chips_html = "".join(
        f'<a class="chip" href="{_esc(_safe_href(href))}" target="_blank" rel="noopener noreferrer" '
        f'aria-label="{_esc(label_aria)}"><span>{_esc(label)}</span>'
        f'<span class="chip__a" aria-hidden="true">&#8599;</span></a>'
        for _kind, href, label, label_aria in chips)
    return (
        f'<li class="row" data-rank="{i}">'
        f'<span class="row__rank" aria-hidden="true">{i:02d}</span>'
        f'<div class="row__body">'
        f'<h3 class="row__title">{title_html}</h3>'
        f'<p class="row__meta"><span>{year}</span><span>{venue}</span><span>{source}</span>'
        f'<span>{cites}</span></p>'
        f'<dl class="row__stats">'
        f'<div><dt>Score</dt><dd>{_num(p.get("score"))}</dd></div>'
        f'<div><dt>Similarity</dt><dd>{_num(p.get("similarity"))}</dd></div>'
        f'<div><dt>Anchor hits</dt><dd>{hits}</dd></div>'
        f'</dl></div>'
        f'<div class="row__side">{chips_html}</div>'
        f'</li>'
    )


def _rail_html(data: dict) -> tuple[str, str]:
    """Return (rail markup, caption sentence)."""
    papers = data.get("papers") or []
    pol = data.get("policy") or {}
    diag = data.get("diagnostics") or {}
    cut = pol.get("effective_cut")
    has_cut = isinstance(cut, (int, float))
    gate = _pct(cut if has_cut else 0.5)
    bound = diag.get("cut_bound_by")
    # Assign rank labels to lanes so near-equal similarities do not overlap their numbers.
    ordered = sorted(papers, key=lambda p: (_clamp01(p.get("similarity")), p.get("rank") or 0))
    lane_last = [-1e9, -1e9, -1e9]
    lanes: dict = {}
    for p in ordered:
        x = _clamp01(p.get("similarity")) * 100.0
        lane = 0
        while lane < 2 and x - lane_last[lane] < 2.6:
            lane += 1
        lane_last[lane] = x
        lanes[p.get("rank")] = lane
    # Phones get vertical lanes so clustered markers stack instead of merging.
    m_lane_last = [-1e9] * 5
    m_lanes: dict = {}
    for p in ordered:
        x = _clamp01(p.get("similarity")) * 100.0
        free = [k for k in range(5) if x - m_lane_last[k] >= 4.5]
        ml = free[0] if free else min(range(5), key=lambda k: m_lane_last[k])
        m_lane_last[ml] = x
        m_lanes[p.get("rank")] = ml
    marks = []
    for p in papers:
        r = p.get("rank")
        marks.append(
            f'<span class="rail__mark" data-mark="{_esc(r)}" '
            f'style="--x:{_pct(p.get("similarity"))};--lane:{lanes.get(r, 0)};--mlane:{m_lanes.get(r, 0)}">'
            f'<span class="rail__n" aria-hidden="true">{_esc(r)}</span></span>')
    ticks = "".join(
        f'<span class="rail__tick{" quarter" if lbl in (".25", ".75") else ""}" style="--x:{pos}%">{lbl}</span>'
        for lbl, pos in (("0", 0), (".25", 25), (".50", 50), (".75", 75), ("1.0", 100)))
    empty = '' if papers else '<p class="rail__empty">No papers passed this policy, so the rail has no markers.</p>'
    gate_html = (
        f'<span class="rail__gate" style="--gate:{gate}"><span class="rail__gate-tag">cut {_num(cut)}</span></span>'
        f'<span class="rail__kept" style="--gate:{gate}"></span>' if has_cut else "")
    caption = (
        f"Similarity is the raw cosine clipped at 0. Marker k is rank k. The gate sits at the "
        f"effective cut {_num(cut)}, set by the {_BIND_LABELS.get(bound, 'similarity rule')}. "
        f"Everything to its right cleared the cut, the anchor gate and dedupe."
        if papers and has_cut else
        "No paper cleared every stage of this run, so there is nothing to place on the rail.")
    rail = (
        f'<figure class="rail" aria-labelledby="rail-heading">'
        f'<div class="rail__legend">'
        f'<span><i class="dot" aria-hidden="true"></i>kept paper</span>'
        f'<span><i class="line" aria-hidden="true"></i>threshold gate</span>'
        f'<span>scale 0 to 1 cosine</span></div>'
        f'<div class="rail__plot" aria-hidden="true">'
        f'<span class="rail__scan"></span>'
        f'{gate_html}'
        f'<span class="rail__track"></span>{ticks}{"".join(marks)}{empty}'
        f'</div>'
        f'<figcaption class="rail__foot"><span>{_esc(caption)}</span>'
        f'<span>{len(papers)} markers</span></figcaption>'
        f'</figure>')
    return rail, caption


def _policy_rows(pol: dict, diag: dict) -> str:
    bound = diag.get("cut_bound_by")
    weights = pol.get("weights") or {}
    anchors = pol.get("anchors") or []
    clamps = pol.get("clamps_fired") or []
    rows = [
        ("Effective cut", _num(pol.get("effective_cut")), f"Highest of the three floors binds: {_BIND_LABELS.get(bound, 'similarity floor')}.", bound == "abs"),
        ("Absolute floor", _num(pol.get("abs_floor")), "Minimum similarity a paper needs; sits above the embedder noise floor.", bound == "abs" and False),
        ("Target keep", _pct(pol.get("target_keep")) if pol.get("target_keep") is not None else "fixed", "Share of the eligible pool the keyword rarity asks the floor to keep.", False),
        ("Robust z cut", _num(pol.get("modz_cut"), 2), "Lower-tail cut on the similarity distribution, tighter for specific queries.", bound == "modz"),
        ("IQR multiplier", _num(pol.get("iqr_mult"), 2), "Fence width; widens with pool size so large pools keep heavier tails.", bound == "iqr"),
        ("Anchor hits", f"{_esc(pol.get('min_anchor_hits'))} of {_esc(pol.get('n_anchors'))}", "Anchors a paper must contain before similarity is considered.", False),
        ("Mean anchor rarity", _num(pol.get("r_bar"), 2), "Pool-grounded IDF of the selected anchors; source: " + _esc(pol.get("rarity_source") or "static") + ".", False),
        ("Max age", f"{_esc(pol.get('max_age'))} yr", "Oldest publication year allowed in this run.", False),
        ("Clamps fired", ", ".join(_esc(c) for c in clamps) if clamps else "none", "Hard bounds that changed a derived value during this run.", False),
    ]
    body = "".join(
        f'<tr><th scope="row">{_esc(k)}</th><td class="val{" is-bind" if hot and k == "Effective cut" else ""}">'
        f'{v if k in ("Anchor hits", "Max age", "Clamps fired") else _esc(v)}</td>'
        f'<td class="why">{why}</td></tr>'
        for k, v, why, hot in rows)
    chips = "".join(f'<li class="chip-static">{_esc(a)}</li>' for a in anchors) or '<li class="chip-static">none selected</li>'
    meters = "".join(
        f'<div class="meter{" meter--rel" if name == "relevance" else ""}">'
        f'<div class="meter__head"><span>{label}</span><b>{round(_clamp01(weights.get(name, 0)) * 100)}%</b></div>'
        f'<div class="meter__track"><span class="meter__fill" style="--w:{_pct(weights.get(name, 0))}"></span></div></div>'
        for name, label in (("relevance", "Relevance"), ("impact", "Impact"), ("recency", "Recency")))
    return (
        f'<div class="policy">'
        f'<table class="ptable"><caption class="sr">Derived policy parameters</caption><tbody>{body}</tbody></table>'
        f'<div class="side">'
        f'<div><h3>Anchors</h3><ul class="chips">{chips}</ul></div>'
        f'<div><h3>Ranking weights</h3>{meters}</div>'
        f'<div><h3>Run state</h3><dl class="state">'
        f'<div><dt>Policy mode</dt><dd>{_esc(pol.get("mode") or "adaptive")}</dd></div>'
        f'<div><dt>Rarity source</dt><dd>{_esc(pol.get("rarity_source") or "static")}</dd></div>'
        f'<div><dt>Embedder</dt><dd>{_esc(diag.get("embedder") or "n/a")}</dd></div>'
        f'</dl></div>'
        f'<p class="side__note">Weights sum to 100%. Intent words in the topic rebalance them; relevance never drops below 50%.</p>'
        f'</div></div>')


def _funnel_html(data: dict) -> tuple[str, str]:
    diag = data.get("diagnostics") or {}
    pol = data.get("policy") or {}
    papers = data.get("papers") or []
    filters = diag.get("filters") or {}
    removed = diag.get("removed") or {}
    returned = _returned_total(diag.get("sources") or {})
    after_filters = int(diag.get("after_filters") or 0)
    gate = int(removed.get("anchor_gate") or 0)
    outliers = int(removed.get("topical_outliers") or 0)
    dups = int(removed.get("duplicates") or 0)
    s2 = after_filters
    s3 = max(0, s2 - gate)
    s4 = max(0, s3 - outliers)
    s5 = max(0, s4 - dups)
    final = len(papers)
    filter_total = sum(int(v or 0) for v in filters.values())
    stages = [
        ("Retrieved", returned, _sources_text(diag.get("sources") or {}), ""),
        ("Eligible", s2, _delta_text(filter_total, filters) if filter_total else "nothing dropped", " stage--drop" if filter_total else ""),
        ("Anchor gate", s3, f"-{gate} failed anchors" if gate else "none dropped", " stage--drop" if gate else ""),
        ("Similarity cut", s4, f"-{outliers} below {_num(pol.get('effective_cut'))}" if outliers else "none dropped", " stage--drop" if outliers else ""),
        ("Dedupe", s5, f"-{dups} duplicates" if dups else "none dropped", " stage--drop" if dups else ""),
        ("Ranked", final, f"top {len(papers)} shown" if pol.get("mode") == "adaptive" else "fallback policy", " stage--final"),
    ]
    items = "".join(
        f'<li class="stage{cls}"><span class="stage__num">{n}</span>'
        f'<span class="stage__label">{_esc(label)}</span>'
        f'<span class="stage__delta">{_esc(delta)}</span></li>'
        for label, n, delta, cls in stages)
    tags = "".join(
        f'<span class="tag">{_esc(_FILTER_LABELS.get(k, k.replace("_", " ")))} <b>{_esc(v)}</b></span>'
        for k, v in filters.items() if v)
    notes = (f'<div class="notes"><span class="notes__label">Filter drops</span>{tags}</div>'
             if tags else '<div class="notes"><span class="notes__label">Filter drops</span><span class="tag">none</span></div>')
    summary = (f"{returned} retrieved, {s2} eligible, {len(papers)} ranked.")
    return f'<ol class="funnel">{items}</ol>{notes}', summary


def _meta_description(topic: str, n: int, returned: int) -> str:
    base = f"Screening sheet for a paperfinder run on {topic}: {returned} papers retrieved, {n} ranked, with the policy thresholds, filter funnel and scores shown."
    if len(base) > 160:
        base = base[:157].rstrip() + "..."
    if len(base) < 50:
        base = base + " Local viewer for one research run."
    return base


def _og_svg(data: dict, token: str = "") -> bytes:
    q = data.get("query") or {}
    pol = data.get("policy") or {}
    topic = str(q.get("topic") or "paperfinder run")
    if len(topic) > 92:
        topic = topic[:89].rstrip() + "..."
    n = len(data.get("papers") or [])
    img = f"""<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">
<rect width="1200" height="630" fill="#ECEDE8"/>
<rect x="0" y="0" width="1200" height="10" fill="#1D46D8"/>
<text x="72" y="96" font-family="monospace" font-size="26" font-weight="700" fill="#12171A">paperfinder</text>
<text x="1128" y="96" text-anchor="end" font-family="monospace" font-size="22" fill="#525E66">SCREENING SHEET</text>
<line x1="72" y1="126" x2="1128" y2="126" stroke="#12171A" stroke-opacity=".4" stroke-width="2"/>
<text x="72" y="248" font-family="Helvetica,Arial,sans-serif" font-size="68" font-weight="800" letter-spacing="-2" fill="#12171A">{_esc(topic)}</text>
<text x="72" y="384" font-family="Helvetica,Arial,sans-serif" font-size="34" fill="#525E66">{n} papers ranked</text>
<line x1="72" y1="454" x2="1128" y2="454" stroke="#12171A" stroke-opacity=".3" stroke-width="2"/>
<circle cx="72" cy="500" r="10" fill="#1D46D8"/>
<line x1="880" y1="486" x2="880" y2="520" stroke="#B8300F" stroke-width="4"/>
<text x="900" y="512" font-family="monospace" font-size="24" fill="#B8300F">cut {_num(pol.get("effective_cut"))}</text>
<text x="72" y="586" font-family="monospace" font-size="22" fill="#525E66">policy {_esc(pol.get("mode") or "fallback")} / {_esc(pol.get("rarity_source") or "static")} rarity</text>
</svg>"""
    return img.encode("utf-8")


def render_page(result, token: str, port: int = 0) -> str:
    data = report.result_to_dict(result, explain=True)
    q = data.get("query") or {}
    pol = data.get("policy") or {}
    diag = data.get("diagnostics") or {}
    papers = data.get("papers") or []
    topic = str(q.get("topic") or "Paperfinder run")
    topic_short = topic if len(topic) <= 56 else topic[:53].rstrip() + "..."
    doc_title = f"paperfinder: {topic_short}"
    if len(doc_title) > 70:
        doc_title = doc_title[:67].rstrip() + "..."
    desc = _meta_description(topic, len(papers), _returned_total(diag.get("sources") or {}))
    origin = f"http://127.0.0.1:{port}" if port else ""
    canonical = f"{origin}/{token}/"
    og_image = f"{origin}/{token}/og.svg"

    rail_html, _caption = _rail_html(data)
    funnel_html, _summary = _funnel_html(data)
    policy_html = _policy_rows(pol, diag)
    rows_html = "".join(_paper_row(i, p) for i, p in enumerate(papers, 1))
    if rows_html:
        results_html = f'<ol class="results">{rows_html}</ol>'
    else:
        results_html = (
            '<div class="empty"><b>No paper survived this screening.</b>'
            'The funnel above shows which stage removed the rest. Widen the topic, raise the age window '
            'with --max-age, or add open-access sources, then run the search again.</div>')

    mode = str(pol.get("mode") or "fallback")
    mode_text = ("Derived from the keyword rarity and the similarity distribution of this pool. "
                 "Every threshold below is a measured result of the run." if mode == "adaptive"
                 else "Fallback policy: the pool or the keyword set was too thin for adaptive thresholds, so fixed defaults apply.")
    returned = _returned_total(diag.get("sources") or {})
    after_filters = int(diag.get("after_filters") or 0)
    lede = (f"<b>{returned} records</b> retrieved, <b>{after_filters}</b> passed eligibility, "
            f"and <b>{len(papers)}</b> made the ranking. The gate, the funnel and every score below "
            f"come from this run.")
    embedder = diag.get("embedder") or "unknown"
    bound = diag.get("cut_bound_by")
    query_text = q.get("retrieval_query") or ""
    weights = pol.get("weights") or {}
    json_ld = json.dumps({
        "@context": "https://schema.org",
        "@type": "WebPage",
        "name": doc_title,
        "description": desc,
        "isPartOf": {"@type": "WebApplication", "name": "paperfinder"},
    }).replace("<", "\\u003c")
    favicon = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E"
               "%3Crect width='32' height='32' fill='%2312171A'/%3E"
               "%3Ccircle cx='16' cy='16' r='8' fill='none' stroke='%23ECEDE8' stroke-width='2'/%3E"
               "%3Ccircle cx='16' cy='16' r='3' fill='%238FA8FF'/%3E%3C/svg%3E")
    js = _JS.replace("__TOKEN__", json.dumps(token))
    title_html = _esc(doc_title)
    desc_html = _esc(desc)
    source_line = _sources_text(diag.get("sources") or {})
    weights_total = sum(_clamp01(weights.get(k, 0)) for k in ("relevance", "impact", "recency")) or 1

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#ECEDE8">
<meta name="color-scheme" content="light dark">
<meta name="description" content="{desc_html}">
<meta name="robots" content="noindex, nofollow">
<title>{title_html}</title>
<link rel="canonical" href="{_esc(canonical)}">
<link rel="icon" href="{favicon}">
<meta property="og:type" content="website">
<meta property="og:title" content="{title_html}">
<meta property="og:description" content="{desc_html}">
<meta property="og:url" content="{_esc(canonical)}">
<meta property="og:image" content="{_esc(og_image)}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{title_html}">
<meta name="twitter:description" content="{desc_html}">
<meta name="twitter:image" content="{_esc(og_image)}">
<script type="application/ld+json">{json_ld}</script>
<style>{_font_css()}{_CSS}</style>
</head>
<body>
<a class="skip" href="#main">Skip to results</a>
<header class="top">
  <div class="wrap top__in">
    <span class="brand">paper<i>finder</i></span>
    <span class="top__mid">Screening sheet</span>
    <span class="top__meta">
      <span>Mode <b>{_esc(mode)}</b></span>
      <span>Embedder <b>{_esc(embedder)}</b></span>
      <span>Local session</span>
    </span>
  </div>
</header>
<main id="main" tabindex="-1" class="wrap">
  <section class="hero" aria-labelledby="topic-title">
    <div>
      <p class="kicker rise" style="--i:0">Research run</p>
      <h1 id="topic-title" class="rise" style="--i:1">{_esc(topic)}</h1>
      <p class="lede rise" style="--i:2">{lede}</p>
    </div>
    <dl class="facts rise" style="--i:3">
      <div><dt>Policy</dt><dd class="hot">{_esc(mode)}</dd></div>
      <div><dt>Effective cut</dt><dd>{_num(pol.get("effective_cut"))}</dd></div>
      <div><dt>Bound by</dt><dd>{_esc(_BIND_LABELS.get(bound, "similarity floor"))}</dd></div>
      <div><dt>Anchors</dt><dd>{_esc(pol.get("n_anchors"))}</dd></div>
      <div><dt>Max age</dt><dd>{_esc(pol.get("max_age"))} yr</dd></div>
    </dl>
  </section>

  <section class="block" aria-labelledby="rail-heading">
    <div class="block__head">
      <h2 id="rail-heading">The gate on the similarity rail</h2>
      <p>Each kept paper is plotted where it scored. Hover or focus a rank in the list below to find its marker.</p>
    </div>
    {rail_html}
  </section>

  <section class="block" aria-labelledby="funnel-heading">
    <div class="block__head">
      <h2 id="funnel-heading">From retrieved pool to ranking</h2>
      <p>Every drop is counted at the stage that made it. Sources: {_esc(source_line)}.</p>
    </div>
    {funnel_html}
  </section>

  <section class="block" aria-labelledby="policy-heading">
    <div class="block__head">
      <h2 id="policy-heading">Policy this run derived</h2>
      <p>{_esc(mode_text)}</p>
    </div>
    {policy_html}
  </section>

  <section class="block" aria-labelledby="results-heading">
    <div class="block__head">
      <h2 id="results-heading">Ranked papers</h2>
      <p>{len(papers)} kept from {after_filters} eligible records, ordered by relevance, impact and recency with weights {round(_clamp01(weights.get("relevance", 0))/weights_total*100)} / {round(_clamp01(weights.get("impact", 0))/weights_total*100)} / {round(_clamp01(weights.get("recency", 0))/weights_total*100)}.</p>
    </div>
    {results_html}
  </section>
</main>
<footer class="wrap foot" aria-label="Session title block">
  <dl class="titleblock">
    <div class="cell c3"><dt>Sheet</dt><dd>paperfinder viewer</dd></div>
    <div class="cell c3"><dt>Policy</dt><dd>{_esc(mode)}</dd></div>
    <div class="cell c3"><dt>Rarity</dt><dd>{_esc(pol.get("rarity_source") or "static")}</dd></div>
    <div class="cell c3"><dt>Embedder</dt><dd>{_esc(embedder)}</dd></div>
    <div class="cell c6"><dt>Retrieval query</dt><dd>{_esc(query_text or topic)}</dd></div>
    <div class="cell c6"><dt>Anchors</dt><dd>{_esc(", ".join(pol.get("anchors") or []) or "none")}</dd></div>
  </dl>
  <div class="foot__action">
    <p id="close-note">Stops the local viewer and releases its port. This page sends no requests to any other host.</p>
    <button id="close-btn" class="btn" type="button">
      <span class="btn__fill" aria-hidden="true"></span>
      <span>Close server</span>
      <span class="btn__a" aria-hidden="true">&#8594;</span>
    </button>
  </div>
</footer>
<script>{js}</script>
</body>
</html>"""


_NOT_FOUND = (b'<!doctype html><html lang="en"><head><meta charset="utf-8">'
              b'<meta name="viewport" content="width=device-width,initial-scale=1">'
              b'<meta name="color-scheme" content="light dark">'
              b'<meta name="robots" content="noindex, nofollow">'
              b'<title>Sheet not found | paperfinder</title><style>'
              b':root{--g:#ECEDE8;--i:#12171A;--m:#525E66;--a:#1D46D8;--s:#B8300F;--l:rgba(18,23,26,.35)}'
              b'@media(prefers-color-scheme:dark){:root{--g:#0B0E10;--i:#EAEDE7;--m:#A0ACAE;--a:#8FA8FF;--s:#FF8266;--l:rgba(234,237,231,.35)}}'
              b'*{box-sizing:border-box}body{margin:0;background:var(--g);color:var(--i);'
              b'font:17px/1.5 system-ui,-apple-system,sans-serif;min-height:100vh;display:flex;flex-direction:column}'
              b'.top{display:flex;justify-content:space-between;padding:16px clamp(18px,4vw,56px);'
              b'border-bottom:1px solid var(--l);font:600 14px ui-monospace,Menlo,monospace}'
              b'.top span:last-child{color:var(--m);font-weight:400}'
              b'main{flex:1;display:flex;flex-direction:column;justify-content:center;max-width:1320px;width:100%;margin:0 auto;padding:40px clamp(18px,4vw,56px)}'
              b'.k{font:12px ui-monospace,Menlo,monospace;letter-spacing:.08em;text-transform:uppercase;color:var(--s);margin:0 0 14px}'
              b'h1{font-size:clamp(2.8rem,8vw,6.4rem);line-height:.92;letter-spacing:-.035em;margin:0;font-weight:800}'
              b'.rail{margin:32px 0 26px;height:2px;background:var(--l);position:relative;max-width:760px}'
              b'.rail i{position:absolute;left:38%;top:-18px;bottom:-18px;width:2px;background:var(--s)}'
              b'.rail b{position:absolute;left:56%;top:-6px;width:12px;height:12px;border-radius:50%;background:var(--a)}'
              b'p.n{color:var(--m);max-width:34rem;margin:0}'
              b'</style></head><body>'
              b'<header class="top"><span>paper<span style="color:var(--a)">finder</span></span><span>Local session</span></header>'
              b'<main><p class="k">Screening sheet</p><h1>Sheet not found</h1>'
              b'<div class="rail" aria-hidden="true"><i></i><b></b></div>'
              b'<p class="n">This viewer only serves the results of the current local session. '
              b'Start a run with paperfinder --serve to open a fresh sheet.</p>'
              b'</main></body></html>')


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "paperfinder"

    def log_message(self, fmt, *args):  # keep the terminal clean
        pass

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):
            end = host.find("]")
            host = host[1:end] if end != -1 else host
        elif ":" in host:
            host = host.rsplit(":", 1)[0]
        return host in _ALLOWED_HOSTS

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _route(self):
        if not self._host_ok():
            return None, 403
        path = urllib.parse.urlsplit(self.path).path
        token = self.server.token
        if path in (f"/{token}", f"/{token}/"):
            return "page", 200
        if path == f"/{token}/data.json":
            return "data", 200
        if path == f"/{token}/shutdown":
            return "shutdown", 200
        if path == f"/{token}/og.svg":
            return "og", 200
        return None, 404

    def do_GET(self):
        route, code = self._route()
        if route is None:
            if code == 404:
                return self._send(404, _NOT_FOUND, "text/html; charset=utf-8")
            return self._send(403, b"forbidden", "text/plain; charset=utf-8")
        if route == "shutdown":
            return self._send(405, b"method not allowed", "text/plain; charset=utf-8")
        self.server.last_activity = time.monotonic()
        if route == "page":
            return self._send(200, self.server.page_bytes, "text/html; charset=utf-8")
        if route == "og":
            return self._send(200, self.server.og_bytes, "image/svg+xml")
        body = json.dumps(self.server.data_dict, ensure_ascii=False).encode("utf-8")
        return self._send(200, body, "application/json; charset=utf-8")

    def do_HEAD(self):
        route, code = self._route()
        if route in ("page", "data", "og"):
            return self.send_error(405)
        return self._send(code if code else 404, b"", "text/plain; charset=utf-8")

    def do_POST(self):
        route, code = self._route()
        if route != "shutdown" or code != 200:
            if code == 403:
                return self._send(403, b"forbidden", "text/plain; charset=utf-8")
            return self._send(404, b"not found", "text/plain; charset=utf-8")
        self.server.last_activity = time.monotonic()
        self._send(200, b'{"closed": true}', "application/json; charset=utf-8")
        threading.Thread(target=self.server.trigger_shutdown, daemon=True).start()


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def trigger_shutdown(self):
        self.done_event.set()
        try:
            self.shutdown()
        except Exception:
            pass


def _idle_monitor(server: _Server, idle_timeout: float):
    while not server.done_event.is_set():
        if time.monotonic() - server.last_activity > idle_timeout:
            server.idle_reaped = True
            server.trigger_shutdown()
            return
        time.sleep(0.1)


def make_server(result, idle_timeout: int = 1800, port: int = 0):
    """Build the viewer server on 127.0.0.1 (port 0 by default). Retries once on bind failure."""
    token = secrets.token_urlsafe(16)
    data = report.result_to_dict(result, explain=True)
    handler = _Handler
    last_err = None
    for _ in range(2):
        try:
            server = _Server(("127.0.0.1", port), handler)
            break
        except OSError as e:
            last_err = e
    else:
        raise last_err
    bound_port = server.server_address[1]
    server.token = token
    server.page_bytes = render_page(result, token, bound_port).encode("utf-8")
    server.data_dict = data
    server.og_bytes = _og_svg(data, token)
    server.idle_timeout = idle_timeout
    server.last_activity = time.monotonic()
    server.done_event = threading.Event()
    server.idle_reaped = False
    url = f"http://127.0.0.1:{bound_port}/{token}/"
    return server, token, url


def serve(result, open_browser: bool = True, idle_timeout: int = 1800) -> None:
    server, _token, url = make_server(result, idle_timeout=idle_timeout)
    started = False
    try:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1},
                                  daemon=True)
        thread.start()
        started = True
        monitor = threading.Thread(target=_idle_monitor, args=(server, idle_timeout), daemon=True)
        monitor.start()
        if open_browser:
            try:
                opened = webbrowser.open(url)
            except Exception:
                opened = False
            if not opened:
                print(f"Open the results in a browser: {url}", file=sys.stderr)
        else:
            print(url, flush=True)
        while not server.done_event.wait(timeout=0.5):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        server.done_event.set()
        if started:
            try:
                server.shutdown()
            except Exception:
                pass
        server.server_close()

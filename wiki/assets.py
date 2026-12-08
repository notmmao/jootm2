# -*- coding: utf-8 -*-
"""传奇数据库静态站点：样式表与前端脚本（wiki/gen_website.py 的配套资源）。"""

CSS = """
:root{--fg:#222;--dim:#777;--line:#e3e3e3;--bg:#faf9f7;--card:#fff;
  --accent:#8a4b2a;--accent2:#f3ece6;--chip:#f6f2ee}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
  font:15px/1.6 "Microsoft YaHei","PingFang SC","Noto Sans CJK SC",sans-serif}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
header{position:sticky;top:0;z-index:10;background:#fff;border-bottom:1px solid var(--line)}
.wrap{max-width:1180px;margin:0 auto;padding:0 18px}
nav{display:flex;gap:2px;align-items:center;height:48px;flex-wrap:wrap}
nav b{font-size:16px;margin-right:14px;color:var(--accent)}
nav a{padding:6px 10px;border-radius:6px;color:#444}
nav a.on,nav a:hover{background:var(--accent2);color:var(--accent);text-decoration:none}
main{padding:22px 0 60px}
h1{font-size:22px;margin:8px 0 4px}
h2{font-size:17px;margin:26px 0 10px;border-left:4px solid var(--accent);padding-left:9px}
h3{font-size:15px;margin:18px 0 8px}
.sub{color:var(--dim);font-size:13px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:18px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.card .n{font-size:26px;font-weight:700;color:var(--accent)}
.toolbar{display:flex;gap:10px;align-items:center;margin:12px 0;flex-wrap:wrap}
.toolbar input{flex:1;min-width:220px;padding:8px 12px;border:1px solid var(--line);
  border-radius:8px;font-size:14px;background:#fff}
.tabs{display:flex;gap:6px;flex-wrap:wrap}
.tab{padding:5px 13px;border:1px solid var(--line);border-radius:999px;cursor:pointer;
  font-size:13px;background:#fff;user-select:none}
.tab.on{background:var(--accent);color:#fff;border-color:var(--accent)}
/* 注意：table 上不能加 overflow:hidden —— 会让表格成为 sticky 的滚动容器，
   粘性表头被下推 48px 并盖住首行（Chrome 实测） */
table{width:100%;border-collapse:collapse;background:var(--card);
  border:1px solid var(--line);border-radius:10px;font-size:14px}
th{position:sticky;top:48px;background:#f1ede9;text-align:left;padding:8px 10px;
  font-weight:600;white-space:nowrap;cursor:pointer;user-select:none}
thead th:first-child{border-top-left-radius:10px}
thead th:last-child{border-top-right-radius:10px}
th:hover{color:var(--accent)}
td{padding:6px 10px;border-top:1px solid var(--line);vertical-align:middle}
tbody tr:hover{background:#fcf7f2}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.icon{width:32px;height:32px;object-fit:contain;image-rendering:pixelated;
  vertical-align:middle;background:repeating-conic-gradient(#eee 0 25%,#fff 0 50%) 0 0/12px 12px;border-radius:4px}
.icon.sm{width:24px;height:24px}
.icon.lg{width:44px;height:44px}
.chip{display:inline-block;margin:2px 4px 2px 0;padding:1px 9px;border-radius:999px;
  background:var(--chip);border:1px solid var(--line);font-size:13px;white-space:nowrap}
.chip i{font-style:normal;color:var(--dim);font-size:12px;margin-left:4px}
/* 计算后爆率：默认隐藏，搜索命中才由 bindRateDisplay() 放开 */
.rate{display:none;color:var(--accent);font-style:normal}
.attr{font-variant-numeric:tabular-nums;white-space:nowrap}
code{font-family:Consolas,Menlo,monospace;font-size:12px;color:var(--accent)}
.mapflag{display:inline-block;padding:1px 7px;border-radius:6px;background:var(--chip);
  border:1px solid var(--line);white-space:nowrap;margin:2px 5px 2px 0}
td .mapflag:last-child{margin-right:0}
/* overflow-x:auto 会生成新的滚动容器，粘性表头若仍 top:48px 会下移压住首行 */
.tblscroll{overflow-x:auto;margin:8px 0 14px}
.tblscroll th{top:0}
details{margin:8px 0 18px}
summary{cursor:pointer;color:var(--accent);font-size:14px;padding:4px 0}
summary:hover{text-decoration:underline}
.mono{font-family:Consolas,Menlo,monospace;font-size:13px}
.warn{color:#b3541e}
.empty{color:var(--dim);padding:18px;text-align:center}
.fgrp{border:1px solid var(--line);border-radius:6px;background:var(--card);padding:8px 12px}
.fgrp>summary{font-weight:600}
/* 第 3 列的 290px 只给 4 列公式表（参数与出处）；技能表第 3 列是「职业」，不能撑宽 */
.ftable td:nth-child(3){min-width:290px;white-space:normal}
.ftable td:nth-child(2) code{white-space:nowrap}
.skilltable td:nth-child(2){min-width:96px;white-space:nowrap}
.skilltable td:nth-child(3){white-space:nowrap}
.skilltable th:nth-child(3),.skilltable td:nth-child(3){text-align:center}
.skilltable td:nth-child(9){min-width:300px;white-space:normal}
.fst{display:inline-block;padding:1px 7px;border-radius:10px;font-size:12px;white-space:nowrap}
.fst-ok{background:#e8f4ea;color:#216b35}
.fst-warn{background:#fdf0df;color:#9a5a13}
.fst-cfg{background:#e9eff8;color:#305b92}
.fst-todo{background:#f6e6e6;color:#a23030}
.two{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media (max-width:760px){.two{grid-template-columns:1fr}}
footer{color:var(--dim);font-size:12px;border-top:1px solid var(--line);padding:16px 0;margin-top:30px}
.back{font-size:13px}
th.wico{width:46px}
#gresults{list-style:none;max-height:56vh;overflow:auto;border:1px solid var(--line);
  border-radius:10px;padding:6px 16px;background:var(--card);margin:0}
#gresults li{padding:3px 0}
/* ---- 地图标注覆盖层：底图纯地形，怪物/出入口标注可独立开关 ---- */
.map-toggles{display:flex;gap:18px;flex-wrap:wrap;margin:10px 0 8px}
.map-toggles label{display:inline-flex;align-items:center;gap:6px;cursor:pointer;
  font-size:14px;user-select:none;padding:4px 10px;border:1px solid var(--line);
  border-radius:999px;background:var(--card)}
.map-toggles label:hover{border-color:var(--accent);color:var(--accent)}
.mapbox{position:relative;width:100%;max-width:720px;line-height:0}
.mapbase{width:100%;display:block;border:1px solid var(--line);border-radius:8px;
  image-rendering:pixelated;background:#282828;cursor:zoom-in}
.map-overlay{position:absolute;inset:0;pointer-events:none}
.mk{position:absolute;transform:translate(-50%,-50%);line-height:1;pointer-events:auto;
  cursor:help;z-index:2}
.mk img{width:20px;height:20px;image-rendering:pixelated;
  filter:drop-shadow(0 0 2px #000) drop-shadow(0 1px 2px #000)}
.mk .mk-dot{display:block;width:12px;height:12px;border-radius:50%;
  background:#ffcc44;border:1px solid #4a2a00;box-shadow:0 0 3px #000}
.mk i{position:absolute;right:-5px;bottom:-5px;font-size:10px;font-style:normal;
  background:#8a2a1c;color:#fff;border-radius:8px;padding:0 4px;min-width:14px;text-align:center}
.mk-gate{font-size:20px;font-weight:700;text-shadow:0 0 3px #000,0 1px 3px #000}
.mk-gate-out{color:#8ef58e}
.mk-gate-in{color:#8ecdf5}
.mk-gate-multi{color:#ffe28e}
.mk[data-tip]:hover::after{content:attr(data-tip);position:absolute;left:50%;bottom:130%;
  transform:translateX(-50%);white-space:pre;z-index:9;pointer-events:none;
  background:rgba(28,28,28,.96);color:#fff;font:12px/1.5 Consolas,Menlo,monospace;
  padding:5px 9px;border-radius:6px;box-shadow:0 2px 8px rgba(0,0,0,.35)}
"""

JS = """
function qs(name){const m=new URLSearchParams(location.search);return m.get(name)||''}
// 搜索框 + 分类 Tab 联合过滤（两态合一，互不覆盖）
function bindList(){
  const inp=document.querySelector('#filter');
  const rows=[...document.querySelectorAll('tbody[data-row] tr[data-row]')];
  if(!inp||!rows.length) return;
  let cat='all';
  const apply=()=>{
    const q=inp.value.trim().toLowerCase();
    rows.forEach(r=>{
      const okQ=!q||(r.dataset.search||'').includes(q);
      const dc=r.dataset.cat||'';
      // 整串相等兼容含空格类目（如 NPC 页「固定 NPC」）；token 匹配支持地图页多标志 data-cat
      const okC=cat==='all'||dc===cat||dc.split(' ').includes(cat);
      r.style.display=(okQ&&okC)?'':'none';
    });
  };
  inp.addEventListener('input',apply);
  const bar=document.querySelector('.tabs');
  if(bar){
    const tabs=[...bar.querySelectorAll('.tab')];
    tabs.forEach(t=>t.addEventListener('click',()=>{
      tabs.forEach(x=>x.classList.toggle('on',x===t));
      cat=t.dataset.cat; apply();
    }));
  }
  const q=qs('q'); if(q){inp.value=q;}
  apply();
}
function bindSort(tableSel){
  const tb=document.querySelector(tableSel); if(!tb) return;
  tb.querySelectorAll('th[data-k]').forEach((th,i)=>{
    let asc=true;
    th.addEventListener('click',()=>{
      const body=tb.querySelector('tbody');
      const rows=[...body.rows];
      const k=th.dataset.k;
      const val=r=>{const c=r.cells[i];const v=c.dataset.v!==undefined?c.dataset.v:c.textContent.trim();
        const n=parseFloat(v.replace(/[^0-9.\\-]/g,''));return isNaN(n)?v:n;};
      rows.sort((a,b)=>{const x=val(a),y=val(b);
        const r=(typeof x==='number'&&typeof y==='number')?x-y:String(x).localeCompare(String(y));
        return asc?r:-r;});
      rows.forEach(r=>body.appendChild(r)); asc=!asc;
    });
  });
}
// 掉落页：爆率默认隐藏；搜索命中才显示「对应爆率」
// 按怪物表：只显示命中物品(或怪物)那几条来源的爆率，列取其中最高的一条；
// 按物品表：命中行显示全部来源爆率，列取该物品最高来源，并把命中行置顶按爆率降序。
function bindRateDisplay(){
  const inp=document.querySelector('#filter');
  if(!inp) return;
  const tables=[...document.querySelectorAll('table[data-rate-col]')];
  if(!tables.length) return;
  const state=tables.map(tb=>{
    const col=+(tb.dataset.rateCol||0);
    return {tb,col,all:tb.dataset.rateMatch==='all',
      th:tb.querySelector('thead tr').cells[col],body:tb.querySelector('tbody'),
      rows:[...tb.querySelector('tbody').rows]};
  });
  const apply=()=>{
    const q=inp.value.trim().toLowerCase();
    state.forEach(s=>{
      if(s.th) s.th.style.display=q?'':'none';
      s.rows.forEach(r=>{
        const cell=r.cells[s.col];
        if(cell) cell.style.display=q?'':'none';
        let best=0,bestTxt='';
        r.querySelectorAll('.rate').forEach(em=>{
          const show=!!q && (s.all||(em.dataset.k||'').includes(q));
          em.style.display=show?'inline':'none';
          if(show){const v=+(em.dataset.v||0); if(v>best){best=v;bestTxt=em.dataset.text||'';}}
        });
        if(!cell) return;
        if(!q) cell.textContent='';
        else if(s.all) cell.textContent=cell.dataset.text||'';
        else {cell.textContent=bestTxt;cell.dataset.v=best?String(best):'0';}
      });
    });
    const s=state.find(x=>x.all);
    if(s){
      if(!q){s.rows.forEach(r=>s.body.appendChild(r));}
      else{
        const rows=[...s.body.rows];
        rows.sort((a,b)=>{
          const ma=(a.dataset.search||'').includes(q),mb=(b.dataset.search||'').includes(q);
          if(ma!==mb) return ma?-1:1;
          if(!ma) return 0;
          return (+((b.cells[s.col]&&b.cells[s.col].dataset.v)||0))
               - (+((a.cells[s.col]&&a.cells[s.col].dataset.v)||0));
        });
        rows.forEach(r=>s.body.appendChild(r));
      }
    }
  };
  inp.addEventListener('input',apply); apply();
}
// 地图标注：两个开关分别切换怪物刷新点 / 出入口标注层；点标记打开原图
function bindMapMarks(){
  const box=document.querySelector('.mapbox'); if(!box) return;
  const base=box.querySelector('.mapbase');
  document.querySelectorAll('[data-layer-toggle]').forEach(cb=>{
    const layer=cb.dataset.layerToggle;
    const apply=()=>box.querySelectorAll('.mk[data-layer="'+layer+'"]')
      .forEach(el=>el.style.display=cb.checked?'':'none');
    cb.addEventListener('change',apply); apply();
  });
  if(base) base.addEventListener('click',()=>window.open(base.getAttribute('src'),'_blank'));
}
document.addEventListener('DOMContentLoaded',()=>{
  bindList();
  bindSort('table[data-sortable]');
  bindRateDisplay();
  bindMapMarks();
  const gs=document.querySelector('#gsearch');
  if(gs){
    gs.addEventListener('input',()=>{
      const q=gs.value.trim().toLowerCase();
      document.querySelectorAll('#gresults li').forEach(li=>{
        li.style.display=(!q||li.dataset.k.includes(q))?'':'none';
      });
    });
  }
});
"""

NAV = [('index.html', '首页'), ('items.html', '物品'), ('skills.html', '技能'),
       ('monsters.html', '怪物'), ('maps.html', '地图'), ('npcs.html', 'NPC'),
       ('dist.html', '分布'), ('drops.html', '掉落'), ('summons.html', '召唤兽'),
       ('differences.html', '本服差异'),
       ('mods.html', '模组'), ('weapon-upgrade.html', '祈炼')]


def page(title: str, body: str, page_file: str, depth: int = 0,
         md: str | None = None, llms: str | None = 'llms.txt') -> str:
    """统一的页面外壳：导航 + 正文 + footer。depth=子目录层级（资源路径前缀）。

    md / llms 是**同目录**相对文件名（不套 depth 前缀），对应 llmstxt.org v2.1：
    rel="alternate" type="text/markdown" 指向本页 .md 版本，rel="describedby" 指向
    覆盖本页的 llms.txt（明细页指向所在分区文件）。md=None 表示本页无 Markdown 版本。
    """
    pre = '../' * depth
    links = ''.join(
        '<a href="' + pre + f + ('" class="on"' if f == page_file else '"') + '>'
        + n + '</a>' for f, n in NAV)
    head_links = ''
    if md:
        head_links += f'<link rel="alternate" type="text/markdown" href="{md}">'
    if llms:
        head_links += f'<link rel="describedby" href="{llms}">'
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · 传奇数据库</title>
{head_links}<link rel="stylesheet" href="{pre}assets/style.css"></head>
<body>
<header><div class="wrap"><nav><b>传奇数据库</b>{links}</nav></div></header>
<main><div class="wrap">
{body}
<footer>数据由 wiki/gen_website.py 生成 · 静态站点，离线可用</footer>
</div></main>
<script src="{pre}assets/app.js"></script>
</body></html>"""
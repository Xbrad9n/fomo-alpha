"""Live dashboard — serve the bot's activity + 'thinking' to your phone over wifi.

Runs a tiny web server that reads the decision log (fomo_trades.jsonl) and the
circuit-breaker state, and renders a mobile-first dashboard. Open your Mac's LAN
IP on your iPhone (same wifi) and Add to Home Screen for an app-like view.

Decoupled from the bot: the watcher writes the log, this reads it. Run them in
two terminals. Read-only — the dashboard never trades.
"""
import json
import os
import socket
import socketserver
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler

TRADES_LOG = "fomo_trades.jsonl"
BREAKER_FILE = "fomo_breaker.json"
HEARTBEAT_FILE = "fomo_heartbeat.json"


def _lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _read_trades(limit=80):
    if not os.path.exists(TRADES_LOG):
        return []
    rows = []
    with open(TRADES_LOG) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except Exception:
                    pass
    return rows[-limit:][::-1]   # newest first


def _read_breaker():
    if os.path.exists(BREAKER_FILE):
        try:
            return json.load(open(BREAKER_FILE))
        except Exception:
            pass
    return {}


def _watcher_health():
    """Is the watch loop actually alive? Judged by heartbeat file freshness,
    not just presence — a crashed process leaves the file in place but stale."""
    if not os.path.exists(HEARTBEAT_FILE):
        return {"status": "unknown", "detail": "no watcher has run yet"}
    try:
        hb = json.load(open(HEARTBEAT_FILE))
    except Exception:
        return {"status": "unknown", "detail": "heartbeat file unreadable"}
    try:
        ts = datetime.fromisoformat(hb["ts_iso"])
    except Exception:
        return {"status": "unknown", "detail": "bad heartbeat timestamp"}
    age_s = (datetime.now(timezone.utc) - ts).total_seconds()
    stale_after = max(60, (hb.get("interval") or 20) * 3)
    if hb.get("last_error") == "process stopped":
        return {"status": "down", "detail": "watcher process stopped", "age_s": age_s}
    if age_s > stale_after:
        return {"status": "down", "detail": f"no heartbeat in {int(age_s)}s "
                 f"(expected every ~{hb.get('interval', 20)}s) — watcher likely crashed",
                 "age_s": age_s}
    if hb.get("last_error"):
        return {"status": "warn", "detail": hb["last_error"], "age_s": age_s}
    return {"status": "ok", "detail": "polling normally", "age_s": age_s}


def _reconstruct_holdings():
    """Rebuild currently-open LIVE positions by diffing buys vs sells in the
    trade log. Necessary because the executor's holdings dict only lives in
    whichever process opened it (watch, spec-trade) - the log is the one
    thing every process shares, so it's the only cross-process source of
    truth the dashboard has."""
    trades = _read_trades(limit=5000)
    per_mint = {}
    for t in reversed(trades):   # oldest first (_read_trades returns newest-first)
        if t.get("mode") != "LIVE" or t.get("status") != "sent":
            continue
        mint = t.get("mint")
        if not mint:
            continue
        p = per_mint.setdefault(mint, {"symbol": t.get("symbol") or mint[:6],
                                        "tokens_raw": 0, "entry_sol": 0.0})
        if t.get("action") == "buy":
            p["tokens_raw"] += t.get("expected_tokens_raw") or 0
            p["entry_sol"] += t.get("size_sol") or 0.0
        elif t.get("action") == "sell":
            sold = t.get("tokens_raw") or 0
            if p["tokens_raw"] > 0:
                p["entry_sol"] *= max(0.0, 1 - min(1.0, sold / p["tokens_raw"]))
            p["tokens_raw"] -= sold
    return {m: v for m, v in per_mint.items() if v["tokens_raw"] > 0}


_HOLDINGS_CACHE = {"ts": 0.0, "data": []}
_HOLDINGS_CACHE_TTL = 15   # seconds - live-price lookups hit Jupiter; don't do
                           # one per dashboard poll (every 4s) or every client


def _holdings_with_prices():
    now = time.time()
    if now - _HOLDINGS_CACHE["ts"] < _HOLDINGS_CACHE_TTL:
        return _HOLDINGS_CACHE["data"]
    positions = _reconstruct_holdings()
    out = []
    if positions:
        from . import jupiter
        for mint, p in positions.items():
            cur_sol = None
            try:
                ok, q = jupiter.quote(mint, jupiter.WSOL, int(p["tokens_raw"]))
                if ok:
                    cur_sol = int(q.get("outAmount", 0)) / 1_000_000_000
            except Exception:
                cur_sol = None
            pnl_pct = (cur_sol / p["entry_sol"] - 1) * 100 if (
                cur_sol is not None and p["entry_sol"] > 0) else None
            out.append({
                "mint": mint, "symbol": p["symbol"],
                "entry_sol": round(p["entry_sol"], 6),
                "current_sol": round(cur_sol, 6) if cur_sol is not None else None,
                "pnl_pct": round(pnl_pct, 1) if pnl_pct is not None else None,
            })
    out.sort(key=lambda h: h["entry_sol"], reverse=True)
    _HOLDINGS_CACHE["ts"] = now
    _HOLDINGS_CACHE["data"] = out
    return out


_BALANCE_CACHE = {"ts": 0.0, "value": None}
_BALANCE_CACHE_TTL = 30   # seconds - getBalance was firing on every 4s client
                          # poll (900/hr per open tab), a real contributor to
                          # burning through Helius's monthly credit quota


def _cached_balance(wallet, helius):
    now = time.time()
    if now - _BALANCE_CACHE["ts"] < _BALANCE_CACHE_TTL:
        return _BALANCE_CACHE["value"]
    try:
        val = helius.rpc("getBalance", [wallet]).get("value", 0) / 1e9
    except Exception:
        val = _BALANCE_CACHE["value"]   # keep stale value on error rather than blanking it
    _BALANCE_CACHE["ts"] = now
    _BALANCE_CACHE["value"] = val
    return val


def collect_data(wallet=None, helius=None):
    trades = _read_trades()
    breaker = _read_breaker()
    watcher = _watcher_health()
    holdings = _holdings_with_prices()
    buys = [t for t in trades if t.get("action") == "buy"
            and t.get("status") in ("would_buy", "sent")]
    sells = [t for t in trades if t.get("action") == "sell"
             and t.get("status") in ("would_sell", "sent")]
    refused = [t for t in trades if t.get("status") == "refused"]
    bal = _cached_balance(wallet, helius) if (wallet and helius is not None) else None
    mode = trades[0].get("mode") if trades else "IDLE"
    return {
        "mode": mode,
        "breaker": breaker,
        "watcher": watcher,
        "holdings": holdings,
        "balance": bal,
        "wallet": wallet,
        "counts": {"total": len(trades), "buys": len(buys),
                   "sells": len(sells), "refused": len(refused)},
        "decisions": trades[:50],
        "updated": datetime.now(timezone.utc).strftime("%H:%M:%S UTC"),
    }


HTML = r"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="FOMO Alpha">
<title>FOMO Alpha</title>
<style>
  :root{
    --bg:#080b12; --card:#121826; --card2:#0e1420; --line:#1f2937;
    --txt:#e6ecf5; --mut:#8493a8; --grn:#3fd68c; --red:#ff5c72;
    --amb:#ffb547; --blu:#4aa3ff; --pur:#a978ff;
  }
  *{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
  body{margin:0;background:var(--bg);color:var(--txt);
    font:15px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
    padding:env(safe-area-inset-top) 0 env(safe-area-inset-bottom)}
  .wrap{max-width:600px;margin:0 auto;padding:16px}
  header{display:flex;align-items:center;justify-content:space-between;margin-bottom:14px}
  h1{font-size:18px;margin:0;letter-spacing:.5px;font-weight:700}
  h1 .dot{color:var(--pur)}
  .mode{font-size:11px;font-weight:700;padding:4px 10px;border-radius:20px;letter-spacing:.5px}
  .mode.LIVE{background:rgba(255,92,114,.15);color:var(--red);border:1px solid var(--red)}
  .mode.DRY-RUN{background:rgba(255,181,71,.13);color:var(--amb);border:1px solid var(--amb)}
  .mode.IDLE{background:rgba(132,147,168,.12);color:var(--mut)}
  .upd{font-size:11px;color:var(--mut);text-align:right;margin-bottom:14px}
  .halt{background:rgba(255,92,114,.15);border:1px solid var(--red);color:var(--red);
    padding:10px 12px;border-radius:12px;font-weight:600;font-size:13px;margin-bottom:12px}
  .watchdown{background:rgba(255,92,114,.15);border:1px solid var(--red);color:var(--red);
    padding:10px 12px;border-radius:12px;font-weight:600;font-size:13px;margin-bottom:12px}
  .watchwarn{background:rgba(255,181,71,.13);border:1px solid var(--amb);color:var(--amb);
    padding:10px 12px;border-radius:12px;font-weight:600;font-size:13px;margin-bottom:12px}
  .grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:14px}
  .tile{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px 14px}
  .tile .lab{font-size:11px;color:var(--mut);text-transform:uppercase;letter-spacing:.5px}
  .tile .val{font-size:20px;font-weight:700;margin-top:3px}
  .tile .val small{font-size:12px;color:var(--mut);font-weight:500}
  .bar{height:5px;background:var(--card2);border-radius:3px;margin-top:8px;overflow:hidden}
  .bar > i{display:block;height:100%;background:var(--grn);border-radius:3px;transition:width .4s}
  .bar > i.warn{background:var(--amb)} .bar > i.max{background:var(--red)}
  .sect{font-size:12px;color:var(--mut);text-transform:uppercase;letter-spacing:.6px;margin:16px 4px 8px}
  .feed{display:flex;flex-direction:column;gap:8px}
  .card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px 14px}
  .row1{display:flex;align-items:center;justify-content:space-between;gap:8px}
  .tok{font-weight:700;font-size:15px;display:flex;align-items:center;gap:8px}
  .act{font-size:10px;font-weight:800;padding:2px 7px;border-radius:6px;letter-spacing:.5px}
  .act.buy{background:rgba(63,214,140,.15);color:var(--grn)}
  .act.sell{background:rgba(74,163,255,.15);color:var(--blu)}
  .badge{font-size:11px;font-weight:700;padding:3px 9px;border-radius:20px}
  .badge.ok{background:rgba(63,214,140,.15);color:var(--grn)}
  .badge.sent{background:rgba(63,214,140,.22);color:var(--grn)}
  .badge.no{background:rgba(255,92,114,.15);color:var(--red)}
  .reason{font-size:12px;color:var(--mut);margin-top:6px}
  .checks{display:flex;flex-wrap:wrap;gap:5px;margin-top:9px}
  .chk{font-size:10px;padding:3px 7px;border-radius:6px;background:var(--card2);color:var(--mut)}
  .chk.ok{color:var(--grn)} .chk.warn{color:var(--amb)} .chk.fail{color:var(--red)}
  .meta{font-size:10px;color:var(--mut);margin-top:7px;font-variant-numeric:tabular-nums}
  .meta a{color:var(--blu);text-decoration:none}
  .empty{text-align:center;color:var(--mut);padding:40px 0;font-size:13px}
  .hold{display:flex;flex-direction:column;gap:8px}
  .hcard{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px 14px}
  .hrow{display:flex;align-items:baseline;justify-content:space-between;gap:8px}
  .hsym{font-weight:700;font-size:15px}
  .hpnl{font-size:15px;font-weight:800;font-variant-numeric:tabular-nums}
  .hpnl.up{color:var(--grn)} .hpnl.down{color:var(--red)} .hpnl.flat{color:var(--mut)}
  .hsub{font-size:11px;color:var(--mut);margin-top:2px;font-variant-numeric:tabular-nums}
  .hbar{position:relative;height:8px;background:var(--card2);border-radius:4px;margin-top:10px;overflow:hidden}
  .hbar .zero{position:absolute;top:0;bottom:0;width:2px;background:var(--line)}
  .hbar .fill{position:absolute;top:0;bottom:0;border-radius:4px}
  .hbar .fill.up{background:var(--grn)} .hbar .fill.down{background:var(--red)}
  .card.group{opacity:.6}
  .act.refused{background:rgba(132,147,168,.15);color:var(--mut)}
</style></head>
<body><div class="wrap">
  <header>
    <h1>FOMO<span class="dot">·</span>ALPHA</h1>
    <span id="mode" class="mode IDLE">IDLE</span>
  </header>
  <div id="upd" class="upd"></div>
  <div id="watcher"></div>
  <div id="halt"></div>
  <div id="tiles"></div>
  <div class="sect">Live holdings</div>
  <div id="holdings" class="hold"><div class="empty">No open positions</div></div>
  <div class="sect">Decisions &amp; reasoning</div>
  <div id="feed" class="feed"><div class="empty">Waiting for activity…</div></div>
</div>
<script>
const $=id=>document.getElementById(id);
function pct(a,b){return b>0?Math.min(100,Math.round(a/b*100)):0}
function barCls(p){return p>=100?'max':(p>=70?'warn':'')}
function tile(lab,val,sub,a,b){
  const p=pct(a,b);
  return `<div class="tile"><div class="lab">${lab}</div>
    <div class="val">${val} <small>${sub||''}</small></div>
    ${b!==undefined?`<div class="bar"><i class="${barCls(p)}" style="width:${p}%"></i></div>`:''}
  </div>`;
}
function pnlBar(pnl){
  if(pnl===null||pnl===undefined) return '';
  const MIN=-100, MAX=300;
  const clamp=v=>Math.max(MIN,Math.min(MAX,v));
  const toPos=v=>(clamp(v)-MIN)/(MAX-MIN)*100;
  const zero=toPos(0), val=toPos(pnl);
  const left=Math.min(zero,val), width=Math.max(1,Math.abs(val-zero));
  const cls=pnl>=0?'up':'down';
  return `<div class="hbar"><div class="zero" style="left:${zero}%"></div>
    <div class="fill ${cls}" style="left:${left}%;width:${width}%"></div></div>`;
}
function holdCard(h){
  const pnl=h.pnl_pct;
  const has=pnl!==null&&pnl!==undefined;
  const pnlCls=!has?'flat':(pnl>=0?'up':'down');
  const pnlTxt=!has?'—':(pnl>=0?'+':'')+pnl.toFixed(1)+'%';
  const cur=h.current_sol!==null&&h.current_sol!==undefined
    ? ` · now ${h.current_sol.toFixed(4)} SOL` : '';
  return `<div class="hcard">
    <div class="hrow"><span class="hsym">${h.symbol}</span><span class="hpnl ${pnlCls}">${pnlTxt}</span></div>
    <div class="hsub">entry ${h.entry_sol.toFixed(4)} SOL${cur}</div>
    ${pnlBar(pnl)}
  </div>`;
}
function groupFeed(items){
  const out=[]; let i=0;
  while(i<items.length){
    const cur=items[i];
    if(cur.status==='refused'){
      let j=i, group=[cur];
      while(j+1<items.length && items[j+1].status==='refused' && items[j+1].reason===cur.reason){
        j++; group.push(items[j]);
      }
      if(group.length>=2){ out.push({__group:true, items:group}); i=j+1; continue; }
    }
    out.push(cur); i++;
  }
  return out;
}
function groupCard(g){
  const items=g.items;
  const syms=[...new Set(items.map(d=>d.symbol||(d.mint||'').slice(0,6)))];
  const shown=syms.slice(0,3).join(', ')+(syms.length>3?` +${syms.length-3} more`:'');
  const reason=items[0].reason||'';
  const tNew=items[0].ts_iso?items[0].ts_iso.slice(11,19)+'Z':'';
  const tOld=items[items.length-1].ts_iso?items[items.length-1].ts_iso.slice(11,19)+'Z':'';
  return `<div class="card group">
    <div class="row1">
      <div class="tok"><span class="act refused">×${items.length}</span>refused</div>
      <span class="badge no">skipped</span>
    </div>
    <div class="reason">${reason}</div>
    <div class="meta">${shown} · ${tOld}–${tNew}</div>
  </div>`;
}
function checkPill(c){
  const s=(c.status||'').toLowerCase();
  const cls=s==='ok'?'ok':(s==='warn'?'warn':'fail');
  return `<span class="chk ${cls}">${c.name}: ${c.status}</span>`;
}
function card(d){
  const act=(d.action||'').toLowerCase();
  const st=d.status||'';
  let badgeCls='no', badgeTxt=st;
  if(st==='would_buy'||st==='would_sell'){badgeCls='ok';badgeTxt=st.replace('would_','would ')}
  else if(st==='sent'){badgeCls='sent';badgeTxt='SENT'}
  else if(st==='refused'){badgeCls='no';badgeTxt='refused'}
  const checks=(d.screen_detail||[]).map(checkPill).join('');
  const t=d.ts_iso?d.ts_iso.slice(11,19)+'Z':'';
  const tx=d.txid?` · <a href="https://solscan.io/tx/${d.txid}" target="_blank">tx</a>`:'';
  const sym=d.symbol||(d.mint||'').slice(0,6);
  return `<div class="card">
    <div class="row1">
      <div class="tok"><span class="act ${act}">${act}</span>${sym}</div>
      <span class="badge ${badgeCls}">${badgeTxt}</span>
    </div>
    ${d.reason?`<div class="reason">${d.reason}</div>`:''}
    ${checks?`<div class="checks">${checks}</div>`:''}
    <div class="meta">${d.mode||''} · ${d.size_sol!==undefined?d.size_sol+' SOL':''} ${t?'· '+t:''}${tx}</div>
  </div>`;
}
async function tick(){
  try{
    const d=await (await fetch('/api?_='+Date.now())).json();
    $('mode').className='mode '+(d.mode||'IDLE');
    $('mode').textContent=d.mode||'IDLE';
    $('upd').textContent='updated '+d.updated+' · '+d.counts.total+' decisions logged';
    const b=d.breaker||{};
    $('halt').innerHTML = b.halted ? `<div class="halt">🛑 HALTED — ${b.halt_reason||''}</div>` : '';
    const w=d.watcher||{};
    if(w.status==='down')
      $('watcher').innerHTML=`<div class="watchdown">🔴 WATCHER DOWN — ${w.detail||'not polling'}</div>`;
    else if(w.status==='warn')
      $('watcher').innerHTML=`<div class="watchwarn">⚠️ watcher had a hiccup — ${w.detail||''}</div>`;
    else if(w.status==='unknown')
      $('watcher').innerHTML=`<div class="watchwarn">⚠️ watcher status unknown — ${w.detail||''}</div>`;
    else $('watcher').innerHTML='';
    const cap=b.day?b:{};
    let tiles='<div class="grid">';
    if(d.balance!==null&&d.balance!==undefined)
      tiles+=tile('Wallet', d.balance.toFixed(4), 'SOL');
    else tiles+=tile('Mode', d.mode||'IDLE','');
    tiles+=tile('Spent today',(cap.spend_sol||0),'SOL',cap.spend_sol||0,0.12);
    tiles+=tile('Open positions',(cap.open_positions||0),'',cap.open_positions||0,3);
    tiles+=tile('Trades today',(cap.trades||0),'',cap.trades||0,10);
    tiles+='</div>';
    tiles+='<div class="grid">'+
      tile('Buys',d.counts.buys,'')+tile('Sells',d.counts.sells,'')+
      tile('Refused',d.counts.refused,'')+tile('Fails',(cap.consecutive_fails||0),'/3')+'</div>';
    $('tiles').innerHTML=tiles;
    const holdings=d.holdings||[];
    $('holdings').innerHTML = holdings.length
      ? holdings.map(holdCard).join('')
      : '<div class="empty">No open positions</div>';
    const feed=d.decisions||[];
    const grouped=groupFeed(feed);
    $('feed').innerHTML = grouped.length
      ? grouped.map(g=>g.__group?groupCard(g):card(g)).join('')
      : '<div class="empty">Waiting for activity…</div>';
  }catch(e){ $('upd').textContent='reconnecting…'; }
}
tick(); setInterval(tick, 4000);
</script>
</body></html>"""


class _Handler(BaseHTTPRequestHandler):
    wallet = None
    helius = None

    def do_GET(self):
        if self.path.startswith("/api"):
            body = json.dumps(collect_data(self.wallet, self.helius)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            body = HTML.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, *a):
        pass   # keep the terminal quiet


def serve(host="0.0.0.0", port=8787, wallet=None, helius=None):
    _Handler.wallet = wallet
    _Handler.helius = helius
    with socketserver.TCPServer((host, port), _Handler) as httpd:
        httpd.serve_forever()

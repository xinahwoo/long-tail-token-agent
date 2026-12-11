const out = document.getElementById('out');
const esc = s => String(s ?? '—').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const usd = v => v == null ? '—' : '$' + Number(v).toLocaleString(undefined, {maximumFractionDigits: v < 1 ? 8 : 0});
const pct = v => v == null ? '—' : (v * 100).toFixed(1) + '%';

fetch('/api/health').then(r => r.json()).then(h => {
  const el = document.getElementById('mode');
  if (!h.ok) {
    el.textContent = 'Configuration error: ' + (h.error || 'invalid CoinGecko settings');
    return;
  }
  if (h.coingecko_plan === 'pro') {
    el.textContent = 'Data mode: CoinGecko Analyst/Pro API (pro-api.coingecko.com, key configured via environment).';
  } else if (h.coingecko_plan === 'demo') {
    el.textContent = 'Data mode: CoinGecko Demo API (api.coingecko.com, key configured via environment).';
  } else {
    el.textContent = 'Data mode: DEGRADED — no CoinGecko API key set; market data via GeckoTerminal public API (rate-limited). Set COINGECKO_PRO_API_KEY (Analyst/Pro) or COINGECKO_DEMO_API_KEY (Demo) for full CoinGecko data.';
  }
}).catch(() => {});

async function run(url) {
  out.innerHTML = '<div class="card">Analyzing… (on-chain + market data)</div>';
  try {
    const r = await fetch(url);
    const d = await r.json();
    if (!r.ok) { out.innerHTML = `<div class="err">${esc(d.error || 'Request failed')}</div>`; return; }
    render(d);
  } catch (e) { out.innerHTML = `<div class="err">Network error: ${esc(e.message)}</div>`; }
}

function marketHeading(d, m) {
  if (d.sample || m.plan === 'sample') return 'Market (sample fixture)';
  if (!d.market) return 'Market (unavailable)';
  if (m.degraded || m.plan === 'degraded') return 'Market (GeckoTerminal public data — degraded mode)';
  if (m.plan === 'pro') return 'Market (CoinGecko Pro/Analyst data)';
  if (m.plan === 'demo') return 'Market (CoinGecko Demo data)';
  return 'Market (CoinGecko data)';
}

function authorityHtml(hasOnchain, authority) {
  if (!hasOnchain) return 'could not verify';
  return authority
    ? '<strong>ACTIVE</strong> <span class="evidence">' + esc(authority) + '</span>'
    : 'renounced / none';
}

function render(d) {
  const m = d.market || {}, o = d.onchain || {}, c = d.concentration || {}, risk = d.risk || {};
  const hasOnchain = Boolean(d.onchain);
  let html = '';
  if (d.sample) html += '<div class="banner">SAMPLE MODE — fixture data for demonstration, not live market or on-chain data.</div>';
  if (m.degraded && !d.sample) html += '<div class="banner">Degraded market-data mode: no CoinGecko API key configured. Figures below come from the GeckoTerminal public API; see source lines and limitations.</div>';
  html += `<div class="card"><div class="grade ${esc(risk.grade)}">${esc(risk.grade)} risk</div>
    <div class="score">Score ${esc(risk.score)}/100 · ${esc(m.name || 'Unknown token')} (${esc(m.symbol || '?')}) · mint <span class="evidence">${esc(d.mint)}</span></div>
    <p class="src">${esc(d.disclaimer)} Generated ${esc(d.generated_at)}.</p></div>`;

  html += `<div class="card"><h3>${esc(marketHeading(d, m))}</h3><table>
    <tr><td>Price</td><td>${usd(m.price_usd)}</td></tr>
    <tr><td>Market cap</td><td>${usd(m.market_cap_usd)}</td></tr>
    <tr><td>FDV</td><td>${usd(m.fdv_usd)}</td></tr>
    <tr><td>24h volume</td><td>${usd(m.volume_24h_usd)}</td></tr>
    <tr><td>24h price change</td><td>${m.price_change_24h_pct == null ? '—' : Number(m.price_change_24h_pct).toFixed(1) + '%'}</td></tr>
    <tr><td>DEX liquidity (top pools)</td><td>${usd(m.liquidity_usd)}</td></tr></table>`;
  if ((m.pools || []).length) {
    html += '<table><tr><td><strong>Top pools</strong></td><td></td></tr>' +
      m.pools.slice(0, 5).map(p => `<tr><td>${esc(p.name)} (${esc(p.dex)})</td><td>reserve ${usd(p.reserve_in_usd)} · 24h vol ${usd(p.volume_24h_usd)}</td></tr>`).join('') + '</table>';
  }
  html += `<p class="src">Source: ${esc(m.source)} · fetched ${esc(m.fetched_at)}${(m.limitations || []).map(l => '<br>Limitation: ' + esc(l)).join('')}</p></div>`;

  html += `<div class="card"><h3>On-chain (Solana)</h3><table>
    <tr><td>Mint authority</td><td>${authorityHtml(hasOnchain, o.mint_authority)}</td></tr>
    <tr><td>Freeze authority</td><td>${authorityHtml(hasOnchain, o.freeze_authority)}</td></tr>
    <tr><td>Decimals / supply</td><td>${esc(o.decimals)} / ${o.supply_ui == null ? '—' : Number(o.supply_ui).toLocaleString()}</td></tr>
    <tr><td>Top 1 / 5 / 10 account share</td><td>${pct(c.top1)} / ${pct(c.top5)} / ${pct(c.top10)} <span class="src">(largest token accounts; may include pool/vault accounts)</span></td></tr></table>
    <p class="src">Source: ${esc(o.source)} · fetched ${esc(o.fetched_at)}${o.slot ? ' · slot ' + esc(o.slot) : ''}</p></div>`;

  html += '<div class="card"><h3>Red flags</h3>' +
    ((risk.flags || []).length
      ? risk.flags.map(f => `<div class="flag ${esc(f.severity)}"><strong>[${esc(f.severity)} +${esc(f.points)}]</strong> ${esc(f.message)}<br><span class="evidence">${esc(f.evidence)}</span></div>`).join('')
      : '<p>No red flags triggered by the current rule set. That is not a safety guarantee.</p>') +
    '</div>';

  if ((risk.unverifiable || []).length)
    html += '<div class="card"><h3>Could not verify</h3><ul>' + risk.unverifiable.map(u => `<li>${esc(u)}</li>`).join('') + '</ul></div>';
  if ((d.errors || []).length)
    html += '<div class="err">' + d.errors.map(esc).join('<br>') + '</div>';
  out.innerHTML = html;
}

document.getElementById('form').addEventListener('submit', e => {
  e.preventDefault();
  const mint = document.getElementById('mint').value.trim();
  if (mint) run('/api/analyze?mint=' + encodeURIComponent(mint));
});
document.getElementById('sample').addEventListener('click', () => run('/api/analyze?sample=1'));
document.querySelectorAll('#examples button').forEach(b => b.addEventListener('click', () => {
  document.getElementById('mint').value = b.dataset.mint;
  run('/api/analyze?mint=' + encodeURIComponent(b.dataset.mint));
}));

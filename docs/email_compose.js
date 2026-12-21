// email_compose.js — the update email's words: each tournament's lines at the
// chosen length, the season theme and highlights, the subject, and the HTML
// version (split from tab_email.js, which calls these from generateEmail).

function emailDirectHistory(t) {
  return (t.historical || []).filter(h => !h.source_section);
}

function emailLastYear(t) {
  if (!emailDirectHistory(t).length) return null;
  return emailDirectHistory(t).sort((a, b) => b.year - a.year)[0];
}
function emailHistAvg(t) {
  if (!emailDirectHistory(t).length) return null;
  const c = emailDirectHistory(t).map(h => h.count);
  if (!c.length) return null;
  return Math.round(c.reduce((a, b) => a + b, 0) / c.length);
}

// Tab-separated table — tabs align natively in every email client
function emailTable(headers, rows) {
  const cell = c => (c !== '' && c != null) ? String(c) : '';
  const line = cols => cols.map(cell).join('\t');
  return line(headers) + '\n' + rows.map(r => line(r)).join('\n');
}

function emailFormatTournament(t, len) {
  const ly = emailLastYear(t);
  const avg = emailHistAvg(t);
  const pace = t.prior_year_pace;
  const name = editionName(t).toUpperCase();
  if (!hasForecast(t)) return `${name}:  We are at ${t.current_count} entries. Forecast unavailable: no completed editions on record.`;
  const sorted = t.historical ? emailDirectHistory(t).sort((a, b) => b.year - a.year) : [];
  const parts = [];
  if (t.history_basis === 'transferred_sections') parts.push(t.history_note);

  // ── SHORT ──
  if (len === 'short') {
    let s = `${name}:  We are at ${t.current_count} entries which projects to ${t.point_estimate} with a range of ${t.ci_lower} to ${t.ci_upper}.`;
    if (ly) s += `  Last year was ${ly.count}.`;
    parts.push(s);
    if (pace) {
      const d = t.current_count - pace.count_at_same_point;
      if (d > 0) parts.push(`At this point last year we were at ${pace.count_at_same_point} and finished at ${pace.final}, so we are ahead of pace.`);
      else if (d < 0) parts.push(`At this point last year we were at ${pace.count_at_same_point} and finished at ${pace.final}, so we are a bit behind.`);
      else parts.push(`At this point last year we were at ${pace.count_at_same_point} and finished at ${pace.final}.`);
    }
    return parts.join('  ');
  }

  // ── MEDIUM ──
  if (len === 'medium') {
    let main = `${name}:  We are at ${t.current_count} entries which projects to ${t.point_estimate} with a range of ${t.ci_lower} to ${t.ci_upper}.`;
    if (ly) {
      const pct = Math.round((t.point_estimate - ly.count) / ly.count * 100);
      if (pct > 10) main += `  Last year was ${ly.count}, so we are ahead.`;
      else if (pct < -10) main += `  Last year was ${ly.count}, so we are still behind.`;
      else if (pct < -3) main += `  Last year was ${ly.count}, so we are a little behind.`;
      else main += `  Last year was ${ly.count}.`;
    }
    parts.push(main);
    if (pace) {
      const d = t.current_count - pace.count_at_same_point;
      if (d > 0) parts.push(`At this point last year we were at ${pace.count_at_same_point} and finished at ${pace.final}, so we are ahead of pace.`);
      else if (d < 0) parts.push(`At this point last year we were at ${pace.count_at_same_point} and finished at ${pace.final}, so we are a bit behind.`);
      else parts.push(`At this point last year we were at ${pace.count_at_same_point} and finished at ${pace.final}.`);
    }
    if (sorted.length >= 2) {
      const rows = [[t.year, t.current_count, t.point_estimate, '']];
      sorted.forEach(h => rows.push([h.year, '', '', h.count]));
      parts.push(emailTable(['YEAR', 'ENTRIES', 'PROJECTION', 'FINAL'], rows));
    }
    return parts.join('\n');
  }

  // ── LONG ──
  parts.push(`${name}:  We are at ${t.current_count} entries which projects to ${t.point_estimate} with a range of ${t.ci_lower} to ${t.ci_upper}.`);

  if (ly) {
    const pct = Math.round((t.point_estimate - ly.count) / ly.count * 100);
    if (pct > 15) parts.push(`Last year was ${ly.count}, so the projection has us well ahead.`);
    else if (pct > 5) parts.push(`Last year was ${ly.count}, so we are tracking ahead.`);
    else if (pct > -5) parts.push(`Last year was ${ly.count}, so we are in the same neighborhood.`);
    else if (pct > -15) parts.push(`Last year was ${ly.count}, so we are still a bit behind.`);
    else parts.push(`Last year was ${ly.count}, so we are lagging.`);
  }

  if (avg && sorted.length >= 3) {
    const pct = Math.round((t.point_estimate - avg) / avg * 100);
    if (pct < -10) parts.push(`The historical average is ${avg}, so we are still below the norm.`);
    else if (pct > 10) parts.push(`The historical average is ${avg}, so we are trending above average.`);
  }

  if (pace) {
    const d = t.current_count - pace.count_at_same_point;
    parts.push(`At this point last year we were at ${pace.count_at_same_point} and finished at ${pace.final}` +
      (d > 0 ? `, so we are ahead of pace.` : d < 0 ? `, so we are behind.` : `.`));
  }

  if (sorted.length >= 3) {
    const counts = sorted.map(h => h.count);
    const worst = Math.min(...counts);
    const best = Math.max(...counts);
    const worstYr = sorted.find(h => h.count === worst).year;
    const bestYr = sorted.find(h => h.count === best).year;
    if (t.point_estimate < worst) parts.push(`The last time we were this low was ${worstYr} when we got ${worst}.`);
    else if (t.point_estimate > best) parts.push(`If we hit the projection, it would be the best year since at least ${bestYr} (${best}).`);
  }

  if (sorted.length >= 2) {
    const rows = [[t.year, t.current_count, t.point_estimate, `${t.ci_lower}-${t.ci_upper}`, '']];
    sorted.forEach(h => rows.push([h.year, '', '', '', h.count]));
    parts.push(emailTable(['YEAR', 'ENTRIES', 'PROJECTION', 'RANGE', 'FINAL'], rows));
  }

  return parts.join('\n');
}

function emailOverallTheme(selected) {
  if (selected.length && selected.every(t => !hasForecast(t))) return 'Forecasts unavailable for the selected events.';
  let ahead = 0, behind = 0, compared = 0;
  selected.forEach(t => {
    const ly = emailLastYear(t);
    if (!ly || ly.count <= 0 || !hasForecast(t)) return;
    compared++;
    const pct = (t.point_estimate - ly.count) / ly.count;
    if (pct > 0.05) ahead++;
    else if (pct < -0.05) behind++;
  });
  if (!compared) return '';
  const total = ahead + behind;
  let theme;
  if (total === 0) theme = 'Things are holding steady across the board.';
  else if (behind === 0) theme = 'The overall theme is improvement across the board.';
  else if (ahead === 0) theme = 'The overall theme is we are still lagging across the board.';
  else if (ahead >= behind) theme = 'The overall theme is a mixed bag \u2014 some improvement, but we are still behind on a few events.';
  else theme = 'The overall theme today is there has been some improvement, but we are still lagging.';
  return compared < selected.length
    ? `Among events with comparable prior editions, ${theme[0].toLowerCase()}${theme.slice(1)}`
    : theme;
}

// ── Highlights: biggest mover, fastest pace, behind-pace flags ──
function emailComputeHighlights(selected) {
  const h = { biggestUp: null, biggestDown: null, fastestPace: null, behindPace: [] };
  selected.forEach(t => {
    const ly = emailLastYear(t);
    if (ly && ly.count > 0 && hasForecast(t)) {
      const pct = (t.point_estimate - ly.count) / ly.count;
      if (!h.biggestUp || pct > h.biggestUp.pct) h.biggestUp = { t, pct };
      if (!h.biggestDown || pct < h.biggestDown.pct) h.biggestDown = { t, pct };
    }
    const pa = getPaceAlert(t);
    if (pa) {
      if (pa.status === 'above_pace' && (!h.fastestPace || pa.deviation_pct > h.fastestPace.pct)) {
        h.fastestPace = { t, pct: pa.deviation_pct };
      }
      if (pa.status === 'below_pace') h.behindPace.push({ t, pct: pa.deviation_pct });
    }
  });
  return h;
}

function emailHighlightBullets(h) {
  const lines = [];
  if (h.biggestUp && h.biggestUp.pct > 0.05) {
    lines.push(`${editionName(h.biggestUp.t)} is the biggest mover, projecting +${Math.round(h.biggestUp.pct * 100)}% vs last year.`);
  }
  if (h.biggestDown && h.biggestDown.pct < -0.05 && (!h.biggestUp || h.biggestDown.t.family !== h.biggestUp.t.family)) {
    lines.push(`${editionName(h.biggestDown.t)} is tracking lowest, projecting ${Math.round(h.biggestDown.pct * 100)}% vs last year.`);
  }
  if (h.fastestPace) {
    lines.push(`${editionName(h.fastestPace.t)} is running ${h.fastestPace.pct > 0 ? '+' : ''}${h.fastestPace.pct}% vs historical pace.`);
  }
  if (h.behindPace.length) {
    const names = h.behindPace.map(x => editionName(x.t)).join(', ');
    lines.push(`Behind pace: ${names}.`);
  }
  return lines;
}

// ── Auto subject line ──
function emailAutoSubject(selected) {
  const today = DATE_FMT.short.format(new Date());
  const n = selected.length;
  if (n === 0) return `CCA Entries Update: ${today}`;
  if (n === 1) return `CCA Entries Update: ${editionName(selected[0])} (${today})`;
  return `CCA Entries Update: ${n} events (${today})`;
}

// ── HTML email formatter (email-client-safe: tables + inline styles, no flex/grid) ──
const EM = {
  bg: '#ffffff', text: '#1a1a1a', muted: '#6a6a6a',
  border: '#d9d9d9', accent: '#c99000',
  green: '#2ca444', red: '#c44646', blue: '#1a6fbc',
  surface: '#f9f7f0',
};

function emailHTMLTable(headers, rows) {
  const th = headers.map(h => `<th style="text-align:left;padding:6px 12px;border-bottom:1px solid ${EM.border};text-transform:uppercase;font-size:11px;letter-spacing:.05em;color:${EM.muted};font-weight:700">${esc(String(h))}</th>`).join('');
  const tr = rows.map(r => {
    const tds = r.map(c => `<td style="padding:6px 12px;border-bottom:1px solid ${EM.border};font-size:14px">${c === '' || c == null ? '&nbsp;' : esc(String(c))}</td>`).join('');
    return `<tr>${tds}</tr>`;
  }).join('');
  return `<table role="presentation" cellpadding="0" cellspacing="0" style="border-collapse:collapse;margin:8px 0 14px;font-family:Arial,Helvetica,sans-serif;border:1px solid ${EM.border}"><thead><tr>${th}</tr></thead><tbody>${tr}</tbody></table>`;
}

function emailHTMLTournament(t, len) {
  const ly = emailLastYear(t);
  const avg = emailHistAvg(t);
  const pace = t.prior_year_pace;
  const sorted = t.historical ? emailDirectHistory(t).sort((a, b) => b.year - a.year) : [];
  const parts = [];
  const name = esc(editionName(t));
  if (!hasForecast(t)) return `<h3>${name}</h3><p>We are at ${esc(fmt(t.current_count))} entries. Forecast unavailable: no completed editions on record.</p>`;
  if (t.history_basis === 'transferred_sections') parts.push(`<p>${esc(t.history_note)}</p>`);
  const B = v => `<strong style="color:${EM.text}">${esc(String(v))}</strong>`;
  const colorFor = pct => pct > 0 ? EM.green : pct < 0 ? EM.red : EM.text;

  parts.push(`<h3 style="margin:22px 0 6px;font-size:15px;font-weight:700;text-transform:uppercase;letter-spacing:.08em;color:${EM.text}">${name}</h3>`);
  parts.push(`<p style="margin:0 0 8px;font-size:14px;line-height:1.55;color:${EM.text}">We are at ${B(t.current_count)} entries which projects to ${B(t.point_estimate)} with a range of ${B(t.ci_lower)}&ndash;${B(t.ci_upper)}.</p>`);

  if (ly) {
    const pct = Math.round((t.point_estimate - ly.count) / ly.count * 100);
    let verdict;
    if (len === 'short') verdict = '';
    else if (pct > 15) verdict = ', so the projection has us well ahead.';
    else if (pct > 5) verdict = ', so we are tracking ahead.';
    else if (pct > -5) verdict = ', so we are in the same neighborhood.';
    else if (pct > -15) verdict = ', so we are still a bit behind.';
    else verdict = ', so we are lagging.';
    parts.push(`<p style="margin:0 0 8px;font-size:14px;line-height:1.55;color:${EM.text}">Last year was ${B(ly.count)}${verdict}</p>`);
  }

  if (pace) {
    const d = t.current_count - pace.count_at_same_point;
    const col = d > 0 ? EM.green : d < 0 ? EM.red : EM.text;
    const suffix = d > 0 ? `, so we are <span style="color:${col};font-weight:600">ahead of pace</span>.`
                 : d < 0 ? `, so we are <span style="color:${col};font-weight:600">a bit behind</span>.`
                 : '.';
    parts.push(`<p style="margin:0 0 8px;font-size:14px;line-height:1.55;color:${EM.text}">At this point last year we were at ${B(pace.count_at_same_point)} and finished at ${B(pace.final)}${suffix}</p>`);
  }

  if (len === 'long' && avg && sorted.length >= 3) {
    const pct = Math.round((t.point_estimate - avg) / avg * 100);
    if (pct < -10) parts.push(`<p style="margin:0 0 8px;font-size:14px;color:${EM.text}">The historical average is ${B(avg)}, so we are still below the norm.</p>`);
    else if (pct > 10) parts.push(`<p style="margin:0 0 8px;font-size:14px;color:${EM.text}">The historical average is ${B(avg)}, so we are trending above average.</p>`);
  }

  if (len === 'long' && sorted.length >= 3) {
    const counts = sorted.map(h => h.count);
    const worst = Math.min(...counts);
    const best = Math.max(...counts);
    const worstYr = sorted.find(h => h.count === worst).year;
    const bestYr = sorted.find(h => h.count === best).year;
    if (t.point_estimate < worst) parts.push(`<p style="margin:0 0 8px;font-size:14px;color:${EM.text}">The last time we were this low was ${worstYr} when we got ${B(worst)}.</p>`);
    else if (t.point_estimate > best) parts.push(`<p style="margin:0 0 8px;font-size:14px;color:${EM.text}">If we hit the projection, it would be the best year since at least ${bestYr} (${B(best)}).</p>`);
  }

  if (len !== 'short' && sorted.length >= 2) {
    const hdrs = len === 'long' ? ['Year', 'Entries', 'Projection', 'Range', 'Final'] : ['Year', 'Entries', 'Projection', 'Final'];
    const rows = [];
    if (len === 'long') {
      rows.push([t.year, t.current_count, t.point_estimate, `${t.ci_lower}\u2013${t.ci_upper}`, '']);
      sorted.forEach(h => rows.push([h.year, '', '', '', h.count]));
    } else {
      rows.push([t.year, t.current_count, t.point_estimate, '']);
      sorted.forEach(h => rows.push([h.year, '', '', h.count]));
    }
    parts.push(emailHTMLTable(hdrs, rows));
  }

  return parts.join('\n');
}

function emailBuildHTML(subject, intro, selected, len, highlights, signoff) {
  const theme = selected.length > 1 ? emailOverallTheme(selected) : '';
  const bullets = emailHighlightBullets(highlights);
  const greeting = intro && intro.trim() ? esc(intro.trim()) : 'Team,';
  const signName = signoff && signoff.trim() ? esc(signoff.trim()) : '';

  const highlightBlock = bullets.length
    ? `<table role="presentation" cellpadding="0" cellspacing="0" style="border-collapse:collapse;background:${EM.surface};border-left:4px solid ${EM.accent};margin:14px 0;width:100%"><tr><td style="padding:12px 16px;font-family:Arial,Helvetica,sans-serif">
        <div style="font-size:11px;text-transform:uppercase;letter-spacing:.1em;color:${EM.muted};font-weight:700;margin-bottom:6px">Highlights</div>
        ${bullets.map(b => `<div style="font-size:14px;line-height:1.5;color:${EM.text};margin:2px 0">&bull; ${esc(b)}</div>`).join('')}
      </td></tr></table>`
    : '';

  const themeBlock = (len !== 'short' && theme)
    ? `<p style="margin:10px 0;font-size:14px;line-height:1.55;color:${EM.text}">${esc(theme)}</p>`
    : '';

  const body = selected.map(t => emailHTMLTournament(t, len)).join('\n');

  return `<div style="font-family:Arial,Helvetica,sans-serif;color:${EM.text};background:${EM.bg};padding:16px 18px;max-width:720px;margin:0 auto">
  <p style="margin:0 0 10px;font-size:14px;color:${EM.text}">${greeting}</p>
  ${highlightBlock}
  ${themeBlock}
  ${body}
  ${signName ? `<p style="margin:20px 0 0;font-size:14px;color:${EM.text}">${signName}</p>` : ''}
</div>`;
}

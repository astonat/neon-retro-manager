(() => {
  const hud = window.neonHud;
  if (!hud) return;

  let dlActive = false;
  let updState = 'idle';

  const btnRoms = document.getElementById('neonGetRomsBtn');
  const btnOrg = document.getElementById('neonOrgBtn');
  const btnFtp = document.getElementById('neonFtpBtn');
  const btnUpd = document.getElementById('neonUpdBtn');

  if (btnRoms) {
    btnRoms.addEventListener('click', () => hud.openOverlay(dlActive ? 'downloads' : 'setup'));
  }
  if (btnOrg) {
    btnOrg.addEventListener('click', () => hud.openOverlay('organizer'));
  }
  if (btnFtp) {
    btnFtp.addEventListener('click', () => hud.openOverlay('ftp'));
  }
  if (btnUpd) {
    btnUpd.addEventListener('click', () => {
      if (updState === 'available') hud.downloadUpdate();
      else if (updState === 'downloaded') hud.installUpdate();
      else hud.checkUpdate();
    });
  }

  hud.onDlBadge((d) => {
    if (!btnRoms || !d) return;
    dlActive = Boolean(d.running);
    btnRoms.classList.toggle('dl-active', dlActive);
    if (dlActive) {
      btnRoms.textContent = `Downloading ${d.done || 0}/${d.total || 0}`;
    } else {
      btnRoms.textContent = 'Get ROMs';
    }
  });

  hud.onUpdaterStatus((st) => {
    if (!btnUpd || !st) return;
    updState = st.state || 'idle';
    btnUpd.classList.toggle('upd-avail', updState === 'available' || updState === 'downloaded');
    if (updState === 'checking') btnUpd.textContent = 'Checking...';
    else if (updState === 'available') btnUpd.textContent = `Update v${st.version}`;
    else if (updState === 'downloading') btnUpd.textContent = `Updating ${Math.round(st.percent || 0)}%`;
    else if (updState === 'downloaded') btnUpd.textContent = 'Restart & Install';
    else if (updState === 'uptodate') {
      btnUpd.textContent = 'Up to date';
      setTimeout(() => { if (updState === 'uptodate') btnUpd.textContent = 'Updates'; }, 3000);
    } else if (updState === 'error') {
      btnUpd.textContent = 'Updates';
      if (st.message) btnUpd.title = st.message;
    }
  });
})();

/* script.js – GridNetX Global & Dashboard Scripts */
document.addEventListener('DOMContentLoaded', () => {

  /* ── Active navigation link highlight ── */
  const currentPath = window.location.pathname;
  document.querySelectorAll('.sidebar-nav a, nav a').forEach(link => {
    const href = link.getAttribute('href');
    if (href === currentPath || (href === '/' && (currentPath === '' || currentPath === '/index.html'))) {
      link.classList.add('active');
    }
  });

  /* ── Only execute dashboard logic if on the dashboard page ── */
  const dashboardApp = document.getElementById('dashboardApp');
  if (!dashboardApp) {
    return;
  }

  // Guard against duplicate initializations
  if (window.__gridnetxDashboardInitialized) {
    return;
  }
  window.__gridnetxDashboardInitialized = true;

  /* ── Chart & State Variables ── */
  const MAX_POINTS = 20;
  const labels = [];
  const powerData = [];
  const solarData = [];
  const voltageData = [];
  const freqData = [];
  let powerChart = null;
  let voltageChart = null;
  let isFetching = false;
  let fetchTimer = null;
  let isFetchingRenewables = false;
  let renewablesTimer = null;

  /* ── Chart.js Global Theming (Light Theme) ── */
  Chart.defaults.color = '#64748B';
  Chart.defaults.borderColor = '#E2E8F0';
  Chart.defaults.font.family = "'Inter', system-ui, -apple-system, sans-serif";
  if (Chart.defaults.plugins && Chart.defaults.plugins.tooltip) {
    Chart.defaults.plugins.tooltip.backgroundColor = '#FFFFFF';
    Chart.defaults.plugins.tooltip.titleColor = '#243447';
    Chart.defaults.plugins.tooltip.bodyColor = '#243447';
    Chart.defaults.plugins.tooltip.borderColor = '#DCE3EA';
    Chart.defaults.plugins.tooltip.borderWidth = 1;
    Chart.defaults.plugins.tooltip.padding = 8;
  }

  /* ── Initialize Charts Once ── */
  function initCharts() {
    const pCanvas = document.getElementById('powerChart');
    const vCanvas = document.getElementById('voltageChart');
    if (!pCanvas || !vCanvas) {
      console.warn('GridNetX: Chart canvas elements not found.');
      return;
    }

    powerChart = new Chart(pCanvas.getContext('2d'), {
      type: 'line',
      data: {
        labels: labels,
        datasets: [
          {
            label: 'Grid Demand (kW)',
            data: powerData,
            borderColor: '#2563A6',
            backgroundColor: 'rgba(37, 99, 166, 0.08)',
            fill: true,
            tension: 0.35,
            pointRadius: 3,
            pointHoverRadius: 6,
          },
          {
            label: 'Simulated Solar (kW)',
            data: solarData,
            borderColor: '#C88719',
            backgroundColor: 'rgba(200, 135, 25, 0.05)',
            fill: false,
            tension: 0.35,
            pointRadius: 3,
            pointHoverRadius: 6,
            borderDash: [5, 4]
          }
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: { duration: 400 },
        interaction: { mode: 'index', intersect: false },
        scales: {
          x: {
            display: true,
            title: { display: true, text: 'Time', color: '#243447', font: { weight: 600 } },
            grid: { color: '#F1F5F9' }
          },
          y: {
            display: true,
            title: { display: true, text: 'Power (kW)', color: '#243447', font: { weight: 600 } },
            grid: { color: '#F1F5F9' }
          }
        },
        plugins: {
          legend: { position: 'top', labels: { color: '#243447', font: { weight: 600 } } }
        }
      }
    });

    voltageChart = new Chart(vCanvas.getContext('2d'), {
      type: 'line',
      data: {
        labels: labels,
        datasets: [
          {
            label: 'Voltage (V)',
            data: voltageData,
            borderColor: '#159BB5',
            backgroundColor: 'rgba(21, 155, 181, 0.08)',
            fill: true,
            tension: 0.35,
            pointRadius: 3,
            pointHoverRadius: 6,
            yAxisID: 'y'
          },
          {
            label: 'Frequency (Hz)',
            data: freqData,
            borderColor: '#21845B',
            backgroundColor: 'rgba(33, 132, 91, 0.08)',
            fill: true,
            tension: 0.35,
            pointRadius: 3,
            pointHoverRadius: 6,
            yAxisID: 'y1'
          }
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: { duration: 400 },
        interaction: { mode: 'index', intersect: false },
        scales: {
          x: {
            display: true,
            title: { display: true, text: 'Time', color: '#243447', font: { weight: 600 } },
            grid: { color: '#F1F5F9' }
          },
          y: {
            display: true,
            position: 'left',
            title: { display: true, text: 'Voltage (V)', color: '#243447', font: { weight: 600 } },
            grid: { color: '#F1F5F9' }
          },
          y1: {
            display: true,
            position: 'right',
            title: { display: true, text: 'Freq (Hz)', color: '#243447', font: { weight: 600 } },
            grid: { drawOnChartArea: false },
            min: 59,
            max: 61
          }
        },
        plugins: {
          legend: { position: 'top', labels: { color: '#243447', font: { weight: 600 } } }
        }
      }
    });
  }

  /* ── Safe Text Helper ── */
  function setText(id, text) {
    const el = document.getElementById(id);
    if (el) el.textContent = text;
  }

  /* ── Update Metric Cards & Health Status ── */
  function updateCards(data) {
    if (!data) return;

    if (typeof data.voltage === 'number') setText('val-voltage', data.voltage.toFixed(1));
    if (typeof data.current === 'number') setText('val-current', data.current.toFixed(1));
    if (typeof data.power === 'number') setText('val-power', (data.power / 1000).toFixed(2));
    if (typeof data.frequency === 'number') setText('val-frequency', data.frequency.toFixed(2));
    if (typeof data.energy === 'number') setText('val-energy', data.energy.toFixed(0));

    const alertCount = Array.isArray(data.new_alerts) ? data.new_alerts.length : 0;
    setText('val-alerts', alertCount);

    if (data.timestamp) {
      let ts = data.timestamp;
      if (!ts.endsWith('Z') && !ts.includes('+')) ts += 'Z';
      const parsedDate = new Date(ts);
      setText('val-timestamp', isNaN(parsedDate) ? data.timestamp : parsedDate.toLocaleTimeString());
    }

    // Grid Health evaluation
    const isHealthy = data.voltage >= 110 && data.voltage <= 125 &&
                      data.frequency >= 59.5 && data.frequency <= 60.5;
    const healthEl = document.getElementById('val-health');
    if (healthEl) {
      healthEl.className = 'status ' + (isHealthy ? 'online' : 'warning');
      healthEl.innerHTML = `<span class="dot"></span> ${isHealthy ? 'Grid Healthy' : 'Grid Warning'}`;
    }

    // Alert card styling indication
    const alertCard = document.querySelector('.metric-card.alerts');
    if (alertCard) {
      if (alertCount > 0) {
        alertCard.classList.add('has-alerts');
      } else {
        alertCard.classList.remove('has-alerts');
      }
    }
  }

  /* ── Append New Data Point to Charts ── */
  function appendData(data) {
    let ts = data.timestamp || new Date().toISOString();
    if (!ts.endsWith('Z') && !ts.includes('+')) ts += 'Z';
    const parsedDate = new Date(ts);
    const timeLabel = isNaN(parsedDate)
      ? new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
      : parsedDate.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });

    labels.push(timeLabel);
    powerData.push(typeof data.power === 'number' ? +(data.power / 1000).toFixed(2) : 0);
    voltageData.push(typeof data.voltage === 'number' ? data.voltage : 0);
    freqData.push(typeof data.frequency === 'number' ? data.frequency : 60);

    if (labels.length > MAX_POINTS) {
      labels.shift();
      powerData.shift();
      voltageData.shift();
      freqData.shift();
      if (solarData.length > 0) solarData.shift();
    }

    if (powerChart) powerChart.update('none');
    if (voltageChart) voltageChart.update('none');
  }

  /* ── Fetch Simulated Renewable Solar Data (Independent of /api/data) ── */
  async function fetchRenewables() {
    if (isFetchingRenewables) return;
    isFetchingRenewables = true;

    const renErr = document.getElementById('renewables-error');
    const renErrMsg = document.getElementById('renewables-error-msg');
    const statusEl = document.getElementById('val-grid-status');

    try {
      const res = await fetch('/api/renewables', { cache: 'no-store' });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}: ${res.statusText}`);
      }
      const rData = await res.json();
      if (rData && rData.status === 'success' && rData.energy_flows) {
        const ef = rData.energy_flows;
        setText('val-solar-output', typeof ef.solar_output_kw === 'number' ? ef.solar_output_kw.toFixed(2) : '---');
        setText('val-grid-import', typeof ef.grid_import_kw === 'number' ? ef.grid_import_kw.toFixed(2) : '---');
        setText('val-solar-export', typeof ef.solar_export_kw === 'number' ? ef.solar_export_kw.toFixed(2) : '---');
        setText('val-renewable-share', typeof ef.renewable_contribution_pct === 'number' ? ef.renewable_contribution_pct.toFixed(1) : '---');

        if (renErr) renErr.style.display = 'none';

        if (statusEl) {
          const statusText = rData.grid_status || 'Active';
          statusEl.innerHTML = `<span class="dot"></span> ${statusText}`;
          if (statusText.includes('Exporting')) {
            statusEl.className = 'status online';
          } else if (statusText.includes('Importing')) {
            statusEl.className = 'status warning';
          } else {
            statusEl.className = 'status online';
          }
        }

        // Align solar series on power chart with current demand observations if chart is active
        if (powerChart && labels.length > 0) {
          while (solarData.length < labels.length - 1) {
            solarData.push(ef.solar_output_kw);
          }
          solarData.push(ef.solar_output_kw);
          while (solarData.length > labels.length) {
            solarData.shift();
          }
          powerChart.update('none');
        }
      } else {
        throw new Error((rData && rData.message) || 'Invalid response structure from /api/renewables');
      }
    } catch (err) {
      console.warn('GridNetX renewables API warning:', err);
      if (renErr) {
        renErr.style.display = 'block';
        if (renErrMsg) renErrMsg.textContent = err.message || 'Simulation endpoint unreachable';
      }
      if (statusEl) {
        statusEl.className = 'status offline';
        statusEl.innerHTML = '<span class="dot"></span> Unavailable';
      }
      // If values were not yet loaded, show N/A
      const currentVal = document.getElementById('val-solar-output');
      if (currentVal && (currentVal.textContent === '---' || currentVal.textContent === 'Loading...')) {
        setText('val-solar-output', 'N/A');
        setText('val-grid-import', 'N/A');
        setText('val-solar-export', 'N/A');
        setText('val-renewable-share', 'N/A');
      }
    } finally {
      isFetchingRenewables = false;
    }
  }

  /* ── Fetch Data from Flask API (Prevents Overlap & Handles Errors) ── */
  async function fetchData() {
    if (isFetching) return;
    isFetching = true;

    const errBanner = document.getElementById('fetch-error');
    try {
      const res = await fetch('/api/data', { cache: 'no-store' });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}: ${res.statusText}`);
      }
      const data = await res.json();
      if (errBanner) errBanner.style.display = 'none';
      updateCards(data);
      appendData(data);
    } catch (err) {
      console.error('GridNetX dashboard API error:', err);
      if (errBanner) {
        errBanner.style.display = 'block';
        errBanner.textContent = `Could not reach /api/data (${err.message}). Retrying...`;
      }
    } finally {
      isFetching = false;
    }
  }

  /* ── Start Dashboard Execution ── */
  if (typeof Chart !== 'undefined') {
    initCharts();
  } else {
    console.warn('GridNetX: Chart.js library not available; running metric cards without charts.');
  }
  fetchData();
  fetchRenewables();
  fetchTimer = setInterval(fetchData, 5000);
  renewablesTimer = setInterval(fetchRenewables, 5000);
});

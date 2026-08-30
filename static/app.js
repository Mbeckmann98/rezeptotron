document.addEventListener('DOMContentLoaded', function () {
  var overlay = document.getElementById('loading-overlay');
  var loadingText = document.getElementById('loading-text');

  // ── Mode tabs ──────────────────────────────────────────────────────────────
  var tabs = document.querySelectorAll('.mode-tab');
  var modeUrl = document.getElementById('mode-url');
  var modeImage = document.getElementById('mode-image');
  var modeBulk = document.getElementById('mode-bulk');

  if (tabs.length) {
    tabs.forEach(function (tab) {
      tab.addEventListener('click', function () {
        tabs.forEach(function (t) { t.classList.remove('active'); });
        tab.classList.add('active');
        var mode = tab.dataset.mode;
        if (modeUrl) modeUrl.classList.toggle('hidden', mode !== 'url');
        if (modeImage) modeImage.classList.toggle('hidden', mode !== 'image');
        if (modeBulk) modeBulk.classList.toggle('hidden', mode !== 'bulk');
      });
    });
  }

  // ── Cover picker (preview page) ───────────────────────────────────────────
  var coverField = document.getElementById('thumbnail-url');
  if (coverField) {
    var coverImg = document.getElementById('cover-img');
    var coverPreview = document.getElementById('cover-preview');
    var coverEmpty = document.getElementById('cover-empty');
    var coverThumbs = document.getElementById('cover-thumbs');
    var coverMsg = document.getElementById('cover-msg');
    var coverUrlInput = document.getElementById('cover-url-input');
    var coverFile = document.getElementById('cover-file');

    function coverNote(text, isError) {
      coverMsg.textContent = text || '';
      coverMsg.classList.toggle('hidden', !text);
      coverMsg.classList.toggle('is-error', !!isError);
    }

    // `src` is what the browser shows; `value` is what the form submits. They
    // differ for uploads, where the value is a server-side ref.
    function setCover(value, src) {
      coverField.value = value || '';
      var hasCover = !!value;
      coverPreview.classList.toggle('hidden', !hasCover);
      coverEmpty.classList.toggle('hidden', hasCover);
      if (hasCover && src) coverImg.src = src;

      coverThumbs.querySelectorAll('.cover-thumb').forEach(function (btn) {
        btn.classList.toggle('active', btn.dataset.url === value);
      });
    }

    function addThumb(url) {
      if (coverThumbs.querySelector('[data-url="' + CSS.escape(url) + '"]')) return;
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'cover-thumb';
      btn.dataset.url = url;
      btn.title = 'Als Titelbild verwenden';
      var img = document.createElement('img');
      img.src = url;
      img.loading = 'lazy';
      img.alt = '';
      btn.appendChild(img);
      coverThumbs.appendChild(btn);
      coverThumbs.classList.remove('hidden');
    }

    coverThumbs.addEventListener('click', function (e) {
      var btn = e.target.closest('.cover-thumb');
      if (!btn) return;
      setCover(btn.dataset.url, btn.dataset.url);
      coverNote('');
    });

    document.getElementById('cover-url-btn').addEventListener('click', function () {
      var url = coverUrlInput.value.trim();
      if (!url) return;
      coverNote('Bild wird geprüft…');
      fetch('/check-image?url=' + encodeURIComponent(url))
        .then(function (r) { return r.json(); })
        .then(function (d) {
          if (!d.ok) { coverNote(d.error || 'Bild konnte nicht geladen werden.', true); return; }
          addThumb(d.url);
          setCover(d.url, d.url);
          coverUrlInput.value = '';
          coverNote('Bild übernommen (' + d.size_kb + ' KB).');
        })
        .catch(function () { coverNote('Bild konnte nicht geprüft werden.', true); });
    });

    var searchBtn = document.getElementById('cover-search-btn');
    searchBtn.addEventListener('click', function () {
      var title = searchBtn.dataset.title || '';
      searchBtn.disabled = true;
      coverNote('Suche läuft…');
      fetch('/search-images?q=' + encodeURIComponent(title))
        .then(function (r) { return r.json(); })
        .then(function (d) {
          var found = d.images || [];
          found.forEach(addThumb);
          coverNote(found.length
            ? found.length + ' Vorschläge gefunden – zum Auswählen anklicken.'
            : 'Die Bildersuche hat nichts geliefert.', found.length === 0);
        })
        .catch(function () { coverNote('Bildersuche fehlgeschlagen.', true); })
        .finally(function () { searchBtn.disabled = false; });
    });

    document.getElementById('cover-upload-btn').addEventListener('click', function () {
      coverFile.click();
    });

    coverFile.addEventListener('change', function () {
      var file = coverFile.files[0];
      if (!file) return;
      var formData = new FormData();
      formData.append('cover', file);
      coverNote('Foto wird hochgeladen…');
      fetch('/cover-upload', { method: 'POST', body: formData })
        .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
        .then(function (res) {
          if (!res.ok) { coverNote(res.d.error || 'Upload fehlgeschlagen.', true); return; }
          var reader = new FileReader();
          reader.onload = function (e) { setCover(res.d.ref, e.target.result); };
          reader.readAsDataURL(file);
          coverNote('Eigenes Foto übernommen (' + res.d.size_kb + ' KB).');
        })
        .catch(function () { coverNote('Upload fehlgeschlagen.', true); })
        .finally(function () { coverFile.value = ''; });
    });

    document.getElementById('cover-clear-btn').addEventListener('click', function () {
      setCover('', '');
      coverNote('Rezept wird ohne Titelbild gespeichert.');
    });

    // A candidate that 404s between extraction and now should not sit there broken
    coverImg.addEventListener('error', function () {
      if (!coverField.value) return;
      coverNote('Das gewählte Bild lädt nicht mehr – bitte ein anderes wählen.', true);
      setCover('', '');
    });
  }

  // ── Core SSE extraction (reusable) ────────────────────────────────────────
  function runExtraction(url, yolo, callbacks) {
    var qs = '/extract-stream?url=' + encodeURIComponent(url) + (yolo ? '&yolo=1' : '');
    var evtSource = new EventSource(qs);
    var finished = false;

    evtSource.onmessage = function (event) {
      var data = event.data;
      if (data.startsWith('STATUS:')) {
        if (callbacks.onStatus) callbacks.onStatus(data.slice(7));
      } else if (data.startsWith('DONE:')) {
        finished = true;
        evtSource.close();
        if (callbacks.onDone) callbacks.onDone(data.slice(5));
      } else if (data.startsWith('YOLO:')) {
        finished = true;
        evtSource.close();
        if (callbacks.onYolo) callbacks.onYolo(data.slice(5));
      } else if (data.startsWith('ERROR:')) {
        finished = true;
        evtSource.close();
        if (callbacks.onError) callbacks.onError(data.slice(6));
      }
    };

    evtSource.onerror = function () {
      if (finished) return;
      evtSource.close();
      if (callbacks.onError) callbacks.onError('Verbindungsfehler – bitte nochmal versuchen.');
    };
  }

  // ── URL extraction (single mode) ──────────────────────────────────────────
  var extractForm = document.getElementById('extract-form');
  if (extractForm) {
    extractForm.addEventListener('submit', function (e) {
      e.preventDefault();
      var url = document.getElementById('url-input').value.trim();
      if (!url) return;

      showOverlay('Verbindung wird aufgebaut…');
      var yoloBox = document.getElementById('yolo-checkbox');
      var yolo = yoloBox && yoloBox.checked;

      runExtraction(url, yolo, {
        onStatus: setOverlayText,
        onDone: function (token) {
          window.location.href = '/preview?token=' + token;
        },
        onYolo: function (token) {
          setOverlayText('Wird direkt in Notion gespeichert…');
          var form = document.createElement('form');
          form.method = 'POST';
          form.action = '/save-yolo';
          var input = document.createElement('input');
          input.type = 'hidden';
          input.name = 'token';
          input.value = token;
          form.appendChild(input);
          document.body.appendChild(form);
          form.submit();
        },
        onError: function (msg) {
          hideOverlay();
          showError(msg);
        }
      });
    });
  }

  // ── Image upload ──────────────────────────────────────────────────────────
  var dropZone = document.getElementById('drop-zone');
  var imageInput = document.getElementById('image-input');
  var previewWrap = document.getElementById('image-preview-wrap');
  var previewImg = document.getElementById('image-preview');
  var changeBtn = document.getElementById('image-change-btn');
  var submitBtn = document.getElementById('image-submit-btn');

  if (dropZone) {
    dropZone.addEventListener('click', function () { imageInput.click(); });

    dropZone.addEventListener('dragover', function (e) {
      e.preventDefault();
      dropZone.classList.add('drag-over');
    });
    dropZone.addEventListener('dragleave', function () { dropZone.classList.remove('drag-over'); });
    dropZone.addEventListener('drop', function (e) {
      e.preventDefault();
      dropZone.classList.remove('drag-over');
      var file = e.dataTransfer.files[0];
      if (file) loadImagePreview(file);
    });

    imageInput.addEventListener('change', function () {
      if (imageInput.files[0]) loadImagePreview(imageInput.files[0]);
    });

    changeBtn.addEventListener('click', function () {
      previewWrap.classList.add('hidden');
      dropZone.classList.remove('hidden');
      imageInput.value = '';
    });

    submitBtn.addEventListener('click', function () {
      var file = imageInput.files[0];
      if (!file) return;

      showOverlay('Bild wird analysiert…');
      var formData = new FormData();
      formData.append('image', file);

      fetch('/upload-image', { method: 'POST', body: formData })
        .then(function (res) { return res.json(); })
        .then(function (data) {
          if (data.error) {
            hideOverlay();
            showError(data.error);
          } else if (document.getElementById('yolo-checkbox').checked) {
            setOverlayText('Wird direkt in Notion gespeichert…');
            var form = document.createElement('form');
            form.method = 'POST';
            form.action = '/save-yolo';
            var inp = document.createElement('input');
            inp.type = 'hidden';
            inp.name = 'token';
            inp.value = data.token;
            form.appendChild(inp);
            document.body.appendChild(form);
            form.submit();
          } else {
            window.location.href = '/preview?token=' + data.token;
          }
        })
        .catch(function () {
          hideOverlay();
          showError('Fehler beim Hochladen – bitte nochmal versuchen.');
        });
    });
  }

  function loadImagePreview(file) {
    var reader = new FileReader();
    reader.onload = function (e) {
      previewImg.src = e.target.result;
      dropZone.classList.add('hidden');
      previewWrap.classList.remove('hidden');
      var dt = new DataTransfer();
      dt.items.add(file);
      imageInput.files = dt.files;
    };
    reader.readAsDataURL(file);
  }

  // ── Bulk mode ─────────────────────────────────────────────────────────────
  // Two strict phases: everything is extracted first, then everything waits
  // together for approval. Never extract → approve → extract → approve.
  //
  // state = { yolo, phase: 'processing'|'review', items: [{
  //   url, status: 'pending'|'processing'|'ready'|'saving'|'saved'|'error',
  //   token, titel, note, notionUrl }] }
  var BULK_KEY = 'bulkSession';

  function bulkLoad() {
    try { return JSON.parse(sessionStorage.getItem(BULK_KEY)) || null; }
    catch (e) { return null; }
  }

  function bulkSave(state) {
    sessionStorage.setItem(BULK_KEY, JSON.stringify(state));
  }

  var bulkStartBtn = document.getElementById('bulk-start-btn');
  if (bulkStartBtn) {
    bulkStartBtn.addEventListener('click', startBulk);
    document.getElementById('bulk-approve-all-btn').addEventListener('click', approveAllBulk);
    document.getElementById('bulk-reset-btn').addEventListener('click', function () {
      sessionStorage.removeItem(BULK_KEY);
      document.getElementById('bulk-queue').classList.add('hidden');
      document.getElementById('bulk-urls').value = '';
      setBulkInputsDisabled(false);
    });

    // Returning from a preview, or reloading mid-batch
    var restored = bulkLoad();
    if (restored && restored.items && restored.items.length) {
      var open = restored.items.some(function (item) {
        return item.status !== 'saved' && item.status !== 'error';
      });
      if (!open && restored.seenComplete) {
        // A finished batch is shown once, then stops hijacking the page.
        sessionStorage.removeItem(BULK_KEY);
      } else {
        if (!open) { restored.seenComplete = true; bulkSave(restored); }
        showBulkTab();
        renderBulk(restored);
        if (restored.phase === 'processing') processBulkNext();
      }
    }
  }

  function showBulkTab() {
    tabs.forEach(function (t) { t.classList.remove('active'); });
    var bulkTab = document.querySelector('[data-mode="bulk"]');
    if (bulkTab) bulkTab.classList.add('active');
    if (modeUrl) modeUrl.classList.add('hidden');
    if (modeImage) modeImage.classList.add('hidden');
    if (modeBulk) modeBulk.classList.remove('hidden');
  }

  function setBulkInputsDisabled(disabled) {
    var textarea = document.getElementById('bulk-urls');
    if (textarea) textarea.disabled = disabled;
    if (bulkStartBtn) {
      bulkStartBtn.disabled = disabled;
      bulkStartBtn.textContent = disabled ? 'Verarbeitung läuft…' : 'Alle verarbeiten';
    }
  }

  function startBulk() {
    var textarea = document.getElementById('bulk-urls');
    var urls = textarea.value.split('\n').map(function (u) { return u.trim(); }).filter(Boolean);
    if (urls.length === 0) return;

    var state = {
      yolo: document.getElementById('yolo-checkbox').checked,
      phase: 'processing',
      items: urls.map(function (url) { return { url: url, status: 'pending' }; })
    };
    bulkSave(state);
    renderBulk(state);
    processBulkNext();
  }

  // Phase 1 — extract every URL back to back, no navigation in between.
  function processBulkNext() {
    var state = bulkLoad();
    if (!state) return;

    var index = -1;
    for (var i = 0; i < state.items.length; i++) {
      if (state.items[i].status === 'pending' || state.items[i].status === 'processing') { index = i; break; }
    }

    if (index === -1) {
      state.phase = 'review';
      bulkSave(state);
      renderBulk(state);
      return;
    }

    var item = state.items[index];
    item.status = 'processing';
    item.note = 'Wird verarbeitet…';
    bulkSave(state);
    renderBulk(state);

    runExtraction(item.url, state.yolo, {
      onStatus: function (msg) {
        var s = bulkLoad();
        if (!s) return;
        s.items[index].note = msg;
        bulkSave(s);
        setBulkItemNote(index, msg);
      },
      onDone: function (token) {
        // Park the recipe for approval instead of jumping to the preview.
        fetch('/recipe-info?token=' + encodeURIComponent(token))
          .then(function (r) { return r.ok ? r.json() : {}; })
          .catch(function () { return {}; })
          .then(function (info) {
            finishBulkItem(index, {
              status: 'ready',
              token: token,
              titel: info.titel || '',
              note: 'Bereit zur Freigabe'
            });
          });
      },
      onYolo: function (token) {
        fetch('/save-yolo', {
          method: 'POST',
          headers: { 'Accept': 'application/json', 'Content-Type': 'application/x-www-form-urlencoded' },
          body: 'token=' + encodeURIComponent(token)
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            finishBulkItem(index, data.error
              ? { status: 'error', note: data.error }
              : { status: 'saved', titel: data.titel || '', notionUrl: data.notion_url, note: 'Gespeichert' });
          })
          .catch(function () {
            finishBulkItem(index, { status: 'error', note: 'Netzwerkfehler beim Speichern.' });
          });
      },
      onError: function (msg) {
        finishBulkItem(index, { status: 'error', note: msg });
      }
    });
  }

  function finishBulkItem(index, patch) {
    var state = bulkLoad();
    if (!state) return;
    var item = state.items[index];
    Object.keys(patch).forEach(function (k) { item[k] = patch[k]; });
    bulkSave(state);
    renderBulk(state);
    processBulkNext();
  }

  // Phase 2 — approvals, one item or all at once.
  function approveBulkItem(index, then) {
    var state = bulkLoad();
    if (!state || !state.items[index] || state.items[index].status !== 'ready') {
      if (then) then();
      return;
    }

    var token = state.items[index].token;
    state.items[index].status = 'saving';
    state.items[index].note = 'Wird gespeichert…';
    bulkSave(state);
    renderBulk(state);

    fetch('/save-yolo', {
      method: 'POST',
      headers: { 'Accept': 'application/json', 'Content-Type': 'application/x-www-form-urlencoded' },
      body: 'token=' + encodeURIComponent(token)
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        patchBulkItem(index, data.error
          ? { status: 'error', note: data.error }
          : { status: 'saved', titel: data.titel || '', notionUrl: data.notion_url, note: 'Gespeichert' });
        if (then) then();
      })
      .catch(function () {
        patchBulkItem(index, { status: 'error', note: 'Netzwerkfehler beim Speichern.' });
        if (then) then();
      });
  }

  function patchBulkItem(index, patch) {
    var state = bulkLoad();
    if (!state) return;
    Object.keys(patch).forEach(function (k) {
      if (k === 'titel' && !patch[k]) return;
      state.items[index][k] = patch[k];
    });
    bulkSave(state);
    renderBulk(state);
  }

  function approveAllBulk() {
    var state = bulkLoad();
    if (!state) return;
    var pending = [];
    state.items.forEach(function (item, i) { if (item.status === 'ready') pending.push(i); });
    if (!pending.length) return;

    var pos = 0;
    (function next() {
      if (pos >= pending.length) return;
      approveBulkItem(pending[pos++], next);
    })();
  }

  function renderBulk(state) {
    var container = document.getElementById('bulk-queue');
    var list = document.getElementById('bulk-queue-list');
    var progressText = document.getElementById('bulk-progress-text');
    var headerActions = document.getElementById('bulk-header-actions');
    if (!container || !list) return;

    container.classList.remove('hidden');
    setBulkInputsDisabled(state.phase === 'processing');

    var counts = { ready: 0, saved: 0, error: 0, open: 0 };
    state.items.forEach(function (item) {
      if (item.status === 'ready') counts.ready++;
      else if (item.status === 'saved') counts.saved++;
      else if (item.status === 'error') counts.error++;
      else counts.open++;
    });

    if (state.phase === 'processing') {
      progressText.textContent = (state.items.length - counts.open) + ' / ' + state.items.length +
        ' verarbeitet – Freigabe kommt am Ende';
    } else if (counts.ready) {
      progressText.textContent = counts.ready + ' von ' + state.items.length + ' Rezepten warten auf Freigabe';
    } else {
      progressText.textContent = '✅ ' + counts.saved + ' / ' + state.items.length + ' gespeichert' +
        (counts.error ? ' · ' + counts.error + ' fehlgeschlagen' : '');
    }

    headerActions.classList.toggle('hidden', state.phase !== 'review');
    document.getElementById('bulk-approve-all-btn').classList.toggle('hidden', counts.ready === 0);

    var labels = {
      pending: 'Wartend', processing: 'Wird verarbeitet…', ready: 'Bereit zur Freigabe',
      saving: 'Wird gespeichert…', saved: 'Gespeichert', error: 'Fehler'
    };
    var icons = {
      pending: '⏸', processing: '⏳', ready: '📝', saving: '⏳', saved: '✅', error: '❌'
    };

    list.innerHTML = '';
    state.items.forEach(function (item, i) {
      var li = document.createElement('li');
      li.className = 'bulk-item ' + item.status;
      li.dataset.bulkIndex = i;

      var icon = document.createElement('span');
      icon.className = 'bulk-item-icon';
      icon.textContent = icons[item.status] || '⏸';
      li.appendChild(icon);

      var main = document.createElement('div');
      main.className = 'bulk-item-main';
      if (item.titel) {
        var title = document.createElement('span');
        title.className = 'bulk-item-title';
        title.textContent = item.titel;
        main.appendChild(title);
      }
      var urlEl = document.createElement('span');
      urlEl.className = 'bulk-item-url';
      urlEl.title = item.url;
      urlEl.textContent = item.url;
      main.appendChild(urlEl);
      li.appendChild(main);

      var status = document.createElement('span');
      status.className = 'bulk-item-status';
      status.textContent = item.note || labels[item.status] || '';
      li.appendChild(status);

      var actions = document.createElement('div');
      actions.className = 'bulk-item-actions';
      if (item.status === 'ready') {
        var check = document.createElement('a');
        check.className = 'btn-mini';
        check.href = '/preview?token=' + encodeURIComponent(item.token) + '&bulk=' + i;
        check.textContent = 'Prüfen';
        actions.appendChild(check);

        var approve = document.createElement('button');
        approve.type = 'button';
        approve.className = 'btn-mini btn-mini-primary';
        approve.textContent = 'Freigeben';
        approve.addEventListener('click', function () { approveBulkItem(i); });
        actions.appendChild(approve);
      } else if (item.status === 'saved' && item.notionUrl) {
        var open = document.createElement('a');
        open.className = 'btn-mini';
        open.href = item.notionUrl;
        open.target = '_blank';
        open.rel = 'noopener';
        open.textContent = 'In Notion';
        actions.appendChild(open);
      }
      li.appendChild(actions);

      list.appendChild(li);
    });
  }

  function setBulkItemNote(index, text) {
    var list = document.getElementById('bulk-queue-list');
    if (!list) return;
    var item = list.querySelector('[data-bulk-index="' + index + '"]');
    if (item) item.querySelector('.bulk-item-status').textContent = text;
  }

  // ── Preview page: opened from the bulk approval list ──────────────────────
  var bulkParam = new URLSearchParams(window.location.search).get('bulk');
  var bulkIndex = bulkParam !== null && /^\d+$/.test(bulkParam) ? parseInt(bulkParam, 10) : -1;
  var isBulkPreview = bulkIndex >= 0 && document.querySelector('form[action="/save"]') !== null;

  if (isBulkPreview) {
    var bulkState = bulkLoad();
    var bulkTotal = bulkState && bulkState.items ? bulkState.items.length : 0;

    var headerEl = document.querySelector('header');
    if (headerEl && bulkTotal) {
      var badge = document.createElement('span');
      badge.className = 'bulk-badge';
      badge.textContent = 'Rezept ' + (bulkIndex + 1) + ' / ' + bulkTotal;
      var backLink = headerEl.querySelector('.back-link');
      if (backLink) headerEl.insertBefore(badge, backLink);
      else headerEl.appendChild(badge);
    }

    var previewSubmitBtn = document.querySelector('button[type="submit"]');
    if (previewSubmitBtn) previewSubmitBtn.textContent = 'Speichern & zurück zur Übersicht';

    var previewBackLink = document.querySelector('.back-link');
    if (previewBackLink) previewBackLink.textContent = '← Zurück zur Freigabe';
  }

  // ── Preview page: save form ───────────────────────────────────────────────
  var saveForm = document.querySelector('form[action="/save"]');
  if (saveForm) {
    saveForm.addEventListener('submit', function (e) {
      if (isBulkPreview) {
        e.preventDefault();
        showOverlay('Wird in Notion gespeichert…');
        fetch('/save', {
          method: 'POST',
          headers: { 'Accept': 'application/json' },
          body: new FormData(saveForm)
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (data.error) {
              hideOverlay();
              showError(data.error);
              return;
            }
            var state = bulkLoad();
            if (state && state.items[bulkIndex]) {
              state.items[bulkIndex].status = 'saved';
              state.items[bulkIndex].titel = data.titel || state.items[bulkIndex].titel;
              state.items[bulkIndex].notionUrl = data.notion_url;
              state.items[bulkIndex].note = 'Gespeichert';
              bulkSave(state);
            }
            window.location.href = '/';
          })
          .catch(function () {
            hideOverlay();
            showError('Fehler beim Speichern – bitte nochmal versuchen.');
          });
      } else {
        showOverlay('Wird in Notion gespeichert…');
      }
    });
  }

  // ── Helpers ───────────────────────────────────────────────────────────────
  function showOverlay(text) {
    if (overlay) overlay.classList.remove('hidden');
    setOverlayText(text);
  }

  function hideOverlay() {
    if (overlay) overlay.classList.add('hidden');
  }

  function setOverlayText(text) {
    if (loadingText) loadingText.textContent = text;
  }

  function showError(msg) {
    var box = document.querySelector('.error-box');
    if (!box) {
      box = document.createElement('div');
      box.className = 'error-box';
      var container = document.querySelector('.container');
      var anchor = container.querySelector('.hero') || container.querySelector('header');
      if (anchor) {
        anchor.insertAdjacentElement('afterend', box);
      } else {
        container.prepend(box);
      }
    }
    box.textContent = 'Fehler: ' + msg;
    box.scrollIntoView({ behavior: 'smooth' });
  }
});

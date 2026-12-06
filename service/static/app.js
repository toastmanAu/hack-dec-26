'use strict';
// Customer page. Every value from the server is written with textContent, never as HTML.
(function () {
  var POLL_MS = 1000;
  var plug = new URLSearchParams(location.search).get('plug') || '';
  var el = function (id) { return document.getElementById(id); };
  var views = ['choose', 'pay', 'on', 'problem'];
  var timer = null;
  var MESSAGES = {
    bad_request: 'This socket is not for sale. Check the sticker and scan it again.',
    busy: 'Someone else is paying for this socket right now. Try again in a minute.',
    cap: 'This socket is already paid up to its limit.',
    node_unavailable: 'The payment node is not answering. Nothing was charged. Try again shortly.',
    plug_unavailable: 'The socket is not answering. Nothing was charged. Try again shortly.',
    network: 'Could not reach the outlet. Check your connection and try again.',
    expired: 'The invoice ran out before it was paid. Nothing was charged.',
    failed: 'Your payment arrived but the socket could not be switched on. Show this page to the operator.'
  };

  function show(name) {
    views.forEach(function (v) { el(v).hidden = v !== name; });
    clearInterval(timer);
    timer = null;
  }

  function problem(code, canRetry) {
    show('problem');
    el('problem-text').textContent = MESSAGES[code] || MESSAGES.network;
    el('retry').hidden = !canRetry;
  }

  function clock(seconds) {
    var s = Math.max(0, Math.floor(seconds));
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    var mm = (h && m < 10 ? '0' : '') + m, ss = (r < 10 ? '0' : '') + r;
    return (h ? h + ':' : '') + mm + ':' + ss;
  }

  function ckb(shannons) {
    return (shannons / 1e8).toLocaleString('en', { maximumFractionDigits: 8 }) + ' CKB';
  }

  function api(method, path, body) {
    return fetch(path, { method: method, body: body ? JSON.stringify(body) : undefined })
      .then(function (resp) {
        return resp.json().then(function (data) { return { ok: resp.ok, data: data }; });
      });
  }

  function drawQr(text) {
    var qr = qrcode(0, 'L');
    qr.addData(text);
    qr.make();
    var n = qr.getModuleCount(), quiet = 4, canvas = el('qr');
    var scale = Math.max(2, Math.floor(640 / (n + quiet * 2)));
    canvas.width = canvas.height = (n + quiet * 2) * scale;
    var ctx = canvas.getContext('2d');
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = '#000';
    for (var y = 0; y < n; y++) {
      for (var x = 0; x < n; x++) {
        if (qr.isDark(y, x)) ctx.fillRect((x + quiet) * scale, (y + quiet) * scale, scale, scale);
      }
    }
  }

  function choose() {
    show('choose');
    api('GET', '/api/status/' + encodeURIComponent(plug)).then(function (r) {
      if (!r.ok) return problem('bad_request', false);
      var left = r.data.remaining_s;
      el('running').hidden = !(left > 0);
      el('running-time').textContent = clock(left);
      return api('GET', '/api/products').then(function (p) {
        var list = el('products');
        list.textContent = '';
        p.data.products.forEach(function (product) {
          var button = document.createElement('button');
          button.type = 'button';
          button.className = 'product';
          var label = document.createElement('span');
          label.textContent = product.label;
          var price = document.createElement('span');
          price.className = 'price';
          price.textContent = ckb(product.amount_shannons);
          button.appendChild(label);
          button.appendChild(price);
          button.addEventListener('click', function () { buy(product, button); });
          list.appendChild(button);
        });
      });
    }).catch(function () { problem('network', true); });
  }

  function buy(product, button) {
    button.disabled = true;
    api('POST', '/api/checkout', { plug_id: plug, product_id: product.id }).then(function (r) {
      if (!r.ok) return problem(r.data.error, true);
      pay(r.data, product);
    }).catch(function () { problem('network', true); });
  }

  function pay(order, product) {
    show('pay');
    el('pay-what').textContent = product.label + ' for ' + ckb(order.amount_shannons);
    el('invoice').value = order.invoice;
    el('copied').hidden = true;
    drawQr(order.invoice);
    var deadline = Date.now() + order.expires_in_s * 1000;
    var tick = function () {
      el('pay-left').textContent = clock((deadline - Date.now()) / 1000);
      api('GET', '/api/session/' + order.payment_hash).then(function (r) {
        if (!r.ok || el('pay').hidden) return;
        var state = r.data.state;
        if (state === 'unlocked' || state === 'claimed') return running(order.payment_hash);
        if (state === 'expired' || state === 'failed') return problem(state, state === 'expired');
      }).catch(function () { /* one missed poll is not an error; the next one retries */ });
    };
    tick();
    timer = setInterval(tick, POLL_MS);
  }

  function running(paymentHash) {
    show('on');
    var tick = function () {
      api('GET', '/api/session/' + paymentHash).then(function (r) {
        if (!r.ok || el('on').hidden) return;
        if (r.data.state === 'failed') return problem('failed', false);
        var left = r.data.remaining_s;
        el('on-left').textContent = clock(left);
        el('on-title').textContent = r.data.state === 'claimed' ? 'Paid. Switching on…'
          : left > 0 ? 'Power is on' : 'Time is up';
        el('again').hidden = left > 0 || r.data.state === 'claimed';
        if (left <= 0 && r.data.state === 'unlocked') { clearInterval(timer); timer = null; }
      }).catch(function () { /* next poll retries */ });
    };
    tick();
    timer = setInterval(tick, POLL_MS);
  }

  el('copy').addEventListener('click', function () {
    var box = el('invoice');
    var done = function () { el('copied').hidden = false; };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(box.value).then(done, function () { box.select(); });
    } else {
      box.select();
    }
  });
  el('retry').addEventListener('click', choose);
  el('again').addEventListener('click', choose);
  el('cancel').addEventListener('click', choose);
  el('plug-name').textContent = plug ? 'Socket ' + plug.replace(/^p/, '') : 'Socket';
  if (/^[a-z0-9]{1,16}$/.test(plug)) choose(); else problem('bad_request', false);
})();

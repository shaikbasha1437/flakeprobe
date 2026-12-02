(function () {
  "use strict";
  var FP = window.FlakeProbe;
  var files = [];
  var nextId = 1;
  var lastResult = null;

  var $ = function (id) { return document.getElementById(id); };

  function el(tag, props, children) {
    var node = document.createElement(tag);
    Object.keys(props || {}).forEach(function (k) {
      if (k === "className") node.className = props[k];
      else if (k === "text") node.textContent = props[k];
      else node.setAttribute(k, props[k]);
    });
    (children || []).forEach(function (c) { node.appendChild(c); });
    return node;
  }

  function addFile(name, text) {
    var entry = { id: nextId++, name: name, runOverride: "", shaOverride: "", parsed: null, error: "" };
    try {
      entry.parsed = FP.parseJUnit(text, name);
    } catch (err) {
      entry.error = err.message;
    }
    files.push(entry);
    return entry;
  }

  function effectiveReports() {
    return files.filter(function (f) { return f.parsed; }).map(function (f) {
      var copy = Object.assign({}, f.parsed);
      if (f.runOverride.trim()) copy.runId = f.runOverride.trim();
      if (f.shaOverride.trim()) copy.sha = f.shaOverride.trim().toLowerCase();
      return copy;
    });
  }

  function renderFiles() {
    var wrap = $("reports-wrap");
    var body = wrap.querySelector("tbody");
    body.textContent = "";
    wrap.hidden = files.length === 0;
    files.forEach(function (f) {
      var row = el("tr");
      row.appendChild(el("td", { text: f.name }));
      if (f.error) {
        var cell = el("td", { colspan: "3", className: "err", text: "Skipped: " + f.error });
        row.appendChild(cell);
      } else {
        var runInput = el("input", { type: "text", "aria-label": "Run id for " + f.name,
          placeholder: f.parsed.runId || "(not in file)" });
        runInput.value = f.runOverride;
        runInput.addEventListener("input", function () { f.runOverride = runInput.value; refresh(false); });
        var shaInput = el("input", { type: "text", "aria-label": "Commit SHA for " + f.name,
          placeholder: f.parsed.sha ? FP.shortSha(f.parsed.sha) : "(not in file)" });
        shaInput.value = f.shaOverride;
        shaInput.addEventListener("input", function () { f.shaOverride = shaInput.value; refresh(false); });
        row.appendChild(el("td", {}, [runInput]));
        row.appendChild(el("td", {}, [shaInput]));
        row.appendChild(el("td", { className: "n", text: String(f.parsed.cases.length) }));
      }
      var remove = el("button", { type: "button", className: "ghost small", text: "Remove",
        "aria-label": "Remove " + f.name });
      remove.addEventListener("click", function () {
        files = files.filter(function (x) { return x.id !== f.id; });
        refresh(true);
      });
      row.appendChild(el("td", {}, [remove]));
      body.appendChild(row);
    });
  }

  function strip(history) {
    var box = el("div", { className: "strip" });
    history.forEach(function (h) {
      var cls = h.retried ? "r" : h.outcome === "passed" ? "" : "f";
      var title = "run " + h.run + ", commit " + FP.shortSha(h.sha) + ": " + h.outcome +
        (h.retried ? " after a retry" : "");
      box.appendChild(el("i", { className: cls, title: title }));
    });
    return box;
  }

  function visibleTests(result) {
    var mode = $("show").value;
    return result.tests.filter(function (t) {
      if (mode === "all") return true;
      if (mode === "problems") return t.verdict !== "stable";
      if (mode === "flaky") return t.verdict === "flaky";
      return t.verdict === "flaky" || t.verdict === "suspect";
    });
  }

  function renderResult() {
    var reports = effectiveReports();
    var cards = $("cards"), body = $("result-table").querySelector("tbody");
    cards.textContent = "";
    body.textContent = "";
    var buttons = ["dl-json", "dl-quarantine", "copy-md"];
    if (!reports.length) {
      lastResult = null;
      buttons.forEach(function (b) { $(b).disabled = true; });
      $("result-status").textContent = files.length ? "None of the files could be read." : "Add reports to see the ranking.";
      return;
    }
    var minFlips = parseInt($("min-flips").value, 10) || 2;
    var result = lastResult = FP.analyze(reports, { minFlips: minFlips });
    buttons.forEach(function (b) { $(b).disabled = false; });
    var s = result.summary;
    [["runs", "runs"], ["commits", "commits"], ["tests", "tests"], ["flaky", "flaky"],
     ["suspect", "suspects"], ["pass_on_retry", "passed on retry"]].forEach(function (pair) {
      cards.appendChild(el("div", { className: "card" }, [el("b", { text: String(s[pair[0]]) }),
        document.createTextNode(pair[1])]));
    });
    var rows = visibleTests(result);
    rows.forEach(function (t, i) {
      var tr = el("tr");
      tr.appendChild(el("td", { className: "n", text: String(i + 1) }));
      tr.appendChild(el("td", {}, [el("span", { className: "v v-" + t.verdict, text: t.verdict })]));
      [t.score, t.runs, t.failures, t.retry_passes, t.flips].forEach(function (n) {
        tr.appendChild(el("td", { className: "n", text: String(n) }));
      });
      var cell = el("td", {}, [el("code", { text: t.id }), strip(t.history)]);
      if (t.reasons.length) cell.appendChild(el("div", { className: "why", text: t.reasons.join("; ") }));
      tr.appendChild(cell);
      body.appendChild(tr);
    });
    $("result-status").textContent = rows.length
      ? FP.summaryLine(s) + "."
      : "No tests match this filter. " + FP.summaryLine(s) + ".";
  }

  function refresh(rerenderFiles) {
    if (rerenderFiles) renderFiles();
    renderResult();
  }

  function setStatus(text) { $("add-status").textContent = text; }

  function readFiles(list) {
    var pending = Array.prototype.slice.call(list);
    if (!pending.length) return;
    var done = 0;
    pending.forEach(function (file) {
      var reader = new FileReader();
      reader.onload = function () { addFile(file.name, String(reader.result)); finish(); };
      reader.onerror = function () {
        files.push({ id: nextId++, name: file.name, runOverride: "", shaOverride: "", parsed: null,
          error: "could not read the file" });
        finish();
      };
      reader.readAsText(file);
    });
    function finish() {
      done += 1;
      if (done === pending.length) {
        setStatus(pending.length + " file(s) added.");
        refresh(true);
      }
    }
  }

  function download(name, text, type) {
    var blob = new Blob([text], { type: type });
    var a = el("a", { href: URL.createObjectURL(blob), download: name });
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
  }

  var drop = $("drop");
  ["dragenter", "dragover"].forEach(function (ev) {
    drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add("over"); });
  });
  ["dragleave", "drop"].forEach(function (ev) {
    drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove("over"); });
  });
  drop.addEventListener("drop", function (e) { readFiles(e.dataTransfer.files); });
  $("file-input").addEventListener("change", function (e) {
    readFiles(e.target.files);
    e.target.value = "";
  });

  $("load-samples").addEventListener("click", function () {
    files = [];
    (window.FLAKEPROBE_SAMPLES || []).forEach(function (s) { addFile(s.name, s.text); });
    setStatus("Loaded " + files.length + " sample reports from ten CI runs on four commits.");
    refresh(true);
  });
  $("clear-all").addEventListener("click", function () {
    files = [];
    setStatus("");
    refresh(true);
  });
  $("add-pasted").addEventListener("click", function () {
    var text = $("paste-text").value.trim();
    if (!text) { setStatus("Paste a report first."); return; }
    var name = $("paste-name").value.trim() || "pasted-" + nextId + ".xml";
    var entry = addFile(name, text);
    setStatus(entry.error ? "That text was not accepted: " + entry.error : "Added " + name + ".");
    if (!entry.error) { $("paste-text").value = ""; $("paste-name").value = ""; }
    refresh(true);
  });
  $("show").addEventListener("change", renderResult);
  $("min-flips").addEventListener("input", renderResult);
  $("dl-json").addEventListener("click", function () {
    if (lastResult) download("flakeprobe-report.json", JSON.stringify(lastResult, null, 2) + "\n", "application/json");
  });
  $("dl-quarantine").addEventListener("click", function () {
    if (lastResult) download("flaky-tests.txt", FP.quarantineText(lastResult, false), "text/plain");
  });
  $("copy-md").addEventListener("click", function () {
    if (!lastResult) return;
    var md = FP.toMarkdown(lastResult);
    var done = function () { $("result-status").textContent = "Markdown summary copied."; };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(md).then(done);
    else download("flakeprobe-summary.md", md, "text/markdown");
  });

  renderFiles();
  renderResult();
  if (window.location.hash === "#sample") $("load-samples").click();
})();

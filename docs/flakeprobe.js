/* Client-side port of the flakeprobe analysis. Works in browsers and in Node. */
(function (root) {
  "use strict";

  var PASSED = "passed", FAILED = "failed", SKIPPED = "skipped";
  var FLAKY = "flaky", SUSPECT = "suspect", FAILING = "failing", STABLE = "stable";
  var ORDER = { flaky: 0, suspect: 1, failing: 2, stable: 3 };
  var SHA_KEYS = ["sha", "commit", "commit_sha", "git_commit", "git_sha", "github_sha",
    "ci_commit_sha", "build_vcs_number"];
  var RUN_KEYS = ["run_id", "run", "github_run_id", "ci_pipeline_id", "build_number", "build_id"];
  var BRANCH_KEYS = ["branch", "git_branch", "github_ref_name", "ci_commit_ref_name"];

  /* ---- a small XML reader (no DOM needed, so it also runs under Node) ---- */

  var ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'" };

  function decode(text) {
    return text.replace(/&(#x[0-9a-fA-F]+|#[0-9]+|[a-zA-Z]+);/g, function (m, body) {
      if (body[0] === "#") {
        var code = body[1] === "x" ? parseInt(body.slice(2), 16) : parseInt(body.slice(1), 10);
        return isNaN(code) ? m : String.fromCodePoint(code);
      }
      return Object.prototype.hasOwnProperty.call(ENTITIES, body) ? ENTITIES[body] : m;
    });
  }

  function local(name) {
    var i = name.lastIndexOf(":");
    return i >= 0 ? name.slice(i + 1) : name;
  }

  function parseXml(text, label) {
    if (/<!(DOCTYPE|ENTITY)/i.test(text)) {
      throw new Error(label + ": DOCTYPE and ENTITY declarations are not accepted");
    }
    var tagRe = /<!--[\s\S]*?-->|<!\[CDATA\[([\s\S]*?)\]\]>|<\?[\s\S]*?\?>|<(\/?)([^\s\/>]+)((?:\s+[^\s=\/>]+\s*=\s*(?:"[^"]*"|'[^']*'))*)\s*(\/?)>|([^<]+)/g;
    var attrRe = /([^\s=\/>]+)\s*=\s*(?:"([^"]*)"|'([^']*)')/g;
    var rootEl = null, stack = [], m;
    var pos = 0;
    while ((m = tagRe.exec(text)) !== null) {
      if (m.index !== pos) throw new Error(label + ": not valid XML");
      pos = tagRe.lastIndex;
      if (m[1] !== undefined) {
        if (stack.length) stack[stack.length - 1].text += m[1];
      } else if (m[3] !== undefined) {
        if (m[2]) {
          var open = stack.pop();
          if (!open || open.tag !== local(m[3])) throw new Error(label + ": not valid XML (mismatched tag)");
        } else {
          var attrs = {}, a;
          attrRe.lastIndex = 0;
          while ((a = attrRe.exec(m[4])) !== null) attrs[local(a[1])] = decode(a[2] !== undefined ? a[2] : a[3]);
          var el = { tag: local(m[3]), attrs: attrs, children: [], text: "" };
          if (stack.length) stack[stack.length - 1].children.push(el);
          else if (rootEl) throw new Error(label + ": not valid XML (several root elements)");
          else rootEl = el;
          if (!m[5]) stack.push(el);
        }
      } else if (m[6] !== undefined && stack.length) {
        stack[stack.length - 1].text += decode(m[6]);
      }
    }
    if (pos !== text.length || stack.length || !rootEl) throw new Error(label + ": not valid XML");
    return rootEl;
  }

  function walk(el, fn) {
    fn(el);
    for (var i = 0; i < el.children.length; i++) walk(el.children[i], fn);
  }

  /* ---- JUnit parsing ---- */

  function parseTimestamp(value) {
    if (value === null || value === undefined || value === "") return null;
    if (typeof value === "number") return value;
    var text = String(value).trim();
    if (/^-?\d+(\.\d+)?$/.test(text)) return parseFloat(text);
    if (!/^\d{4}-\d{2}-\d{2}/.test(text)) return null;
    if (!/(Z|[+-]\d{2}:?\d{2})$/.test(text)) text += "Z";
    var ms = Date.parse(text);
    return isNaN(ms) ? null : ms / 1000;
  }

  function normalizeSha(value) {
    if (value === null || value === undefined) return null;
    var text = String(value).trim();
    if (!text) return null;
    return /^[0-9a-fA-F]{7,64}$/.test(text) ? text.toLowerCase() : text;
  }

  function clean(value) {
    if (value === null || value === undefined) return null;
    var text = String(value).trim();
    return text || null;
  }

  function propertyKey(name) {
    var key = name.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
    return key.indexOf("flakeprobe_") === 0 ? key.slice("flakeprobe_".length) : key;
  }

  function caseId(classname, name) {
    classname = classname.trim();
    name = name.trim();
    if (!classname || classname === name) return name;
    return classname + "::" + name;
  }

  function oneLine(text) {
    return text.split(/\s+/).filter(Boolean).join(" ").slice(0, 240);
  }

  function attemptsFor(caseEl) {
    var earlier = [], final = PASSED, message = "", reruns = 0;
    caseEl.children.forEach(function (child) {
      var tag = child.tag;
      var msg = function () { return oneLine(child.attrs.message || child.text || ""); };
      if (tag === "flakyFailure" || tag === "flakyError") {
        earlier.push(FAILED);
        message = message || msg();
      } else if (tag === "rerunFailure" || tag === "rerunError") {
        reruns += 1;
        message = message || msg();
      } else if (tag === "failure" || tag === "error") {
        final = FAILED;
        message = msg();
      } else if (tag === "skipped" && final === PASSED) {
        final = SKIPPED;
      }
    });
    if (reruns && final === PASSED) final = FAILED;
    var attempts = earlier.slice();
    for (var i = 0; i < reruns; i++) attempts.push(FAILED);
    attempts.push(final);
    return { attempts: attempts, message: message };
  }

  function first(props, keys) {
    for (var i = 0; i < keys.length; i++) {
      if (Object.prototype.hasOwnProperty.call(props, keys[i])) return props[keys[i]];
    }
    return null;
  }

  function parseJUnit(text, name) {
    var rootEl = parseXml(text, name);
    if (rootEl.tag !== "testsuites" && rootEl.tag !== "testsuite") {
      throw new Error(name + ": root element <" + rootEl.tag + "> is not a JUnit report");
    }
    var merged = {}, order = [], stamps = [], props = {};
    walk(rootEl, function (el) {
      if (el.tag === "testsuite") {
        var s = parseTimestamp(el.attrs.timestamp);
        if (s !== null) stamps.push(s);
      }
      if (el.tag === "property" && el.attrs.name && el.attrs.value !== undefined && el.attrs.value.trim()) {
        var key = propertyKey(el.attrs.name);
        if (!Object.prototype.hasOwnProperty.call(props, key)) props[key] = el.attrs.value.trim();
      }
      if (el.tag !== "testcase") return;
      var nm = el.attrs.name || "";
      if (!nm.trim()) return;
      var id = caseId(el.attrs.classname || "", nm);
      var r = attemptsFor(el);
      if (!Object.prototype.hasOwnProperty.call(merged, id)) {
        merged[id] = { id: id, attempts: r.attempts, message: r.message };
        order.push(id);
      } else {
        merged[id].attempts = merged[id].attempts.concat(r.attempts);
        merged[id].message = r.message || merged[id].message;
      }
    });
    return {
      name: name,
      cases: order.map(function (id) { return merged[id]; }),
      runId: clean(first(props, RUN_KEYS)),
      sha: normalizeSha(first(props, SHA_KEYS)),
      timestamp: stamps.length ? Math.min.apply(null, stamps) : null,
      branch: clean(first(props, BRANCH_KEYS)),
    };
  }

  /* ---- analysis ---- */

  function finalOutcome(c) { return c.attempts[c.attempts.length - 1]; }
  function passedOnRetry(c) {
    return finalOutcome(c) === PASSED && c.attempts.slice(0, -1).indexOf(FAILED) >= 0;
  }

  function groupRuns(reports) {
    var runs = {}, order = [];
    reports.forEach(function (r) {
      var key = r.runId ? "run:" + r.runId : "file:" + r.name;
      var run = runs[key];
      if (!run) {
        run = runs[key] = { key: key, runId: r.runId, sha: r.sha, timestamp: r.timestamp,
          branch: r.branch, cases: [], index: {}, sources: [] };
        order.push(key);
      } else {
        run.sha = run.sha || r.sha;
        run.branch = run.branch || r.branch;
        if (r.timestamp !== null) {
          run.timestamp = run.timestamp === null ? r.timestamp : Math.min(run.timestamp, r.timestamp);
        }
      }
      run.sources.push(r.name);
      r.cases.forEach(function (c) {
        var known = run.index[c.id];
        if (!known) {
          known = { id: c.id, attempts: c.attempts.slice(), message: c.message };
          run.index[c.id] = known;
          run.cases.push(known);
        } else {
          known.attempts = known.attempts.concat(c.attempts);
          known.message = c.message || known.message;
        }
      });
    });
    return order.map(function (k) { return runs[k]; });
  }

  function numeric(v) {
    return v !== null && v !== undefined && /^-?\d+(\.\d+)?$/.test(String(v).trim()) ? parseFloat(v) : null;
  }

  function orderRuns(runs) {
    if (runs.length && runs.every(function (r) { return r.timestamp !== null; })) {
      return runs.slice().sort(function (a, b) { return a.timestamp - b.timestamp; });
    }
    if (runs.length && runs.every(function (r) { return numeric(r.runId) !== null; })) {
      return runs.slice().sort(function (a, b) { return numeric(a.runId) - numeric(b.runId); });
    }
    return runs.slice();
  }

  function runLabel(run) {
    if (run.runId) return run.runId;
    return run.sources.length ? run.sources[0].replace(/\\/g, "/").split("/").pop() : run.key;
  }

  function shortSha(sha) { return sha ? sha.slice(0, 7) : "-"; }

  // Python's round() rounds halves to even; match it so scores agree.
  function roundHalfEven(x) {
    var f = Math.floor(x), diff = x - f;
    if (diff > 0.5) return f + 1;
    if (diff < 0.5) return f;
    return f % 2 === 0 ? f : f + 1;
  }

  function round4(x) { return Math.round(x * 10000) / 10000; }

  function analyze(reports, opts) {
    var minFlips = Math.max(1, (opts && opts.minFlips) || 2);
    var runs = orderRuns(groupRuns(reports));
    var ids = [], seen = {}, per = {};
    runs.forEach(function (run) {
      run.cases.forEach(function (c) {
        if (!seen[c.id]) { seen[c.id] = true; ids.push(c.id); per[c.id] = []; }
        per[c.id].push([run, c]);
      });
    });

    var tests = ids.map(function (id) {
      var t = { id: id, verdict: STABLE, score: 0, runs: 0, passes: 0, failures: 0, skipped: 0,
        retry_passes: 0, flips: 0, flip_rate: 0, fail_rate: 0, sha_conflicts: 0, flaky_shas: [],
        last_outcome: PASSED, last_failure: "", reasons: [], history: [] };
      var bySha = {}, seq = [];
      per[id].forEach(function (pair) {
        var run = pair[0], c = pair[1], out = finalOutcome(c);
        if (out === SKIPPED) { t.skipped += 1; return; }
        t.runs += 1;
        seq.push(out);
        if (out === PASSED) t.passes += 1;
        else { t.failures += 1; t.last_failure = c.message || t.last_failure; }
        var retried = passedOnRetry(c);
        if (retried) t.retry_passes += 1;
        if (run.sha) (bySha[run.sha] = bySha[run.sha] || []).push(out);
        t.history.push({ run: runLabel(run), sha: run.sha, outcome: out, retried: retried });
      });
      if (!seq.length) { t.last_outcome = SKIPPED; return t; }

      t.last_outcome = seq[seq.length - 1];
      for (var i = 1; i < seq.length; i++) if (seq[i] !== seq[i - 1]) t.flips += 1;
      t.flip_rate = seq.length > 1 ? round4(t.flips / (seq.length - 1)) : 0;
      t.fail_rate = round4(t.failures / t.runs);
      var multi = Object.keys(bySha).filter(function (s) { return bySha[s].length > 1; });
      var conflicts = multi.filter(function (s) {
        return bySha[s].indexOf(PASSED) >= 0 && bySha[s].indexOf(FAILED) >= 0;
      }).sort();
      t.sha_conflicts = conflicts.length;
      t.flaky_shas = conflicts;

      if (conflicts.length) {
        t.reasons.push("passed and failed on the same commit (" +
          conflicts.slice(0, 3).map(shortSha).join(", ") + (conflicts.length > 3 ? ", ..." : "") + ")");
      }
      if (t.retry_passes) t.reasons.push("passed on retry in " + t.retry_passes + " run(s)");
      if (conflicts.length || t.retry_passes) t.verdict = FLAKY;
      else if (t.flips >= minFlips && t.passes && t.failures) {
        t.verdict = SUSPECT;
        t.reasons.push("changed result " + t.flips + " times across " + t.runs + " runs");
      } else if (t.failures && t.last_outcome === FAILED) {
        t.verdict = FAILING;
        t.reasons.push(t.failures === t.runs ? "failed in every run" : "failing in the latest run");
      }
      var shaPart = multi.length ? t.sha_conflicts / multi.length : 0;
      var retryPart = t.runs ? Math.min(1, 4 * t.retry_passes / t.runs) : 0;
      var flipPart = t.runs >= 3 ? t.flip_rate : 0;
      t.score = t.verdict === STABLE ? 0 : roundHalfEven(100 * (0.4 * shaPart + 0.3 * retryPart + 0.3 * flipPart));
      return t;
    });

    tests.sort(function (a, b) {
      return ORDER[a.verdict] - ORDER[b.verdict] || b.score - a.score || b.failures - a.failures ||
        (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
    });

    var shas = {};
    runs.forEach(function (r) { if (r.sha) shas[r.sha] = true; });
    var count = function (v) { return tests.filter(function (t) { return t.verdict === v; }).length; };
    return {
      summary: { runs: runs.length, commits: Object.keys(shas).length, tests: tests.length,
        flaky: count(FLAKY), suspect: count(SUSPECT), failing: count(FAILING), stable: count(STABLE),
        pass_on_retry: tests.filter(function (t) { return t.retry_passes > 0; }).length },
      tests: tests,
    };
  }

  /* ---- Markdown and quarantine text, same layout as the Python tool ---- */

  function mdEscape(s) { return s.replace(/\|/g, "\\|").replace(/`/g, "'").replace(/\n/g, " "); }

  function summaryLine(s) {
    return s.tests + " tests across " + s.runs + " runs and " + s.commits + " commits: " + s.flaky +
      " flaky, " + s.suspect + " suspect, " + s.failing + " failing, " + s.stable + " stable";
  }

  function toMarkdown(result, top) {
    top = top || 20;
    var out = ["## Flaky test report", "", summaryLine(result.summary) + ".", ""];
    var rows = result.tests.filter(function (t) { return t.verdict === FLAKY || t.verdict === SUSPECT; });
    if (!rows.length) { out.push("No flaky tests found."); return out.join("\n") + "\n"; }
    out.push("| # | Verdict | Score | Runs | Failed | Passed on retry | Flips | Test |");
    out.push("| ---: | --- | ---: | ---: | ---: | ---: | ---: | --- |");
    rows.slice(0, top).forEach(function (t, i) {
      out.push("| " + (i + 1) + " | " + t.verdict + " | " + t.score + " | " + t.runs + " | " + t.failures +
        " | " + t.retry_passes + " | " + t.flips + " | `" + mdEscape(t.id) + "` |");
    });
    if (rows.length > top) out.push("", (rows.length - top) + " more not shown.");
    out.push("", "<details><summary>Why each test was flagged</summary>", "");
    rows.slice(0, top).forEach(function (t) { out.push("- `" + mdEscape(t.id) + "`: " + t.reasons.join("; ")); });
    out.push("", "</details>");
    return out.join("\n") + "\n";
  }

  function quarantineText(result, includeSuspects) {
    return result.tests
      .filter(function (t) { return t.verdict === FLAKY || (includeSuspects && t.verdict === SUSPECT); })
      .map(function (t) { return t.id; }).sort().join("\n") + "\n";
  }

  var api = { parseJUnit: parseJUnit, analyze: analyze, toMarkdown: toMarkdown,
    quarantineText: quarantineText, shortSha: shortSha, summaryLine: summaryLine };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.FlakeProbe = api;
})(typeof window !== "undefined" ? window : this);

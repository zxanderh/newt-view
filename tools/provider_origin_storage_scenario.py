#!/usr/bin/env python3
"""Probe WebStorage origin enumeration, usage, quota, and deletion isolation."""
import json
import pathlib
import secrets
import time
import urllib.parse

import waydroid

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/.OriginStorageActivity"
SCENARIO_TIMEOUT_SECONDS = 85
STEPS = ("seedA", "seedB", "verifyA", "verifyB", "rewriteA")
GETTER_METHODS = ("getOrigins", "getUsageForOrigin", "getQuotaForOrigin",
                  "getUsageForOrigin", "getQuotaForOrigin")


def _plan(base_a, base_b, nonce):
    token_a, token_b = nonce + "-A", nonce + "-B"
    urls = {}
    for step in STEPS:
        base, token = (base_a, token_a) if step.endswith("A") else (base_b, token_b)
        query = urllib.parse.urlencode({"runId": nonce + "-" + step, "step": step, "token": token})
        urls[step] = base + "/storage-origin?" + query
    origin_a = urllib.parse.urlsplit(base_a)
    origin_b = urllib.parse.urlsplit(base_b)
    return {"runId": nonce, "profileSuffix": "storage_origins_" + nonce,
            "tokenA": token_a, "tokenB": token_b, "urls": urls,
            "originA": f"{origin_a.scheme}://{origin_a.netloc}",
            "originB": f"{origin_b.scheme}://{origin_b.netloc}"}


def _validate(plan, activity, browser_reports, expected_provider, baseline=False,
              expect_deletion_isolation=True):
    problems = []
    if plan["originA"] == plan["originB"]:
        problems.append("fixture origins are not distinct")
    if not isinstance(activity, dict):
        activity = {}
    problems.extend(_validate_activity(plan, activity, expected_provider))
    reports = []
    for step in STEPS:
        report = browser_reports.get(step)
        if not isinstance(report, dict):
            problems.append(f"{step} browser report missing")
            continue
        reports.append(report)
        token = plan["tokenA"] if step.endswith("A") else plan["tokenB"]
        origin = plan["originA"] if step.endswith("A") else plan["originB"]
        before = plan["tokenB"] if step == "verifyB" else None
        after = None if step == "verifyA" else token
        cookie_before = token if step in ("verifyA", "verifyB", "rewriteA") else None
        expected = {"runId": plan["runId"] + "-" + step, "step": step, "origin": origin,
                    "idbBefore": before, "idbAfter": after, "cookieBefore": cookie_before,
                    "cookieAfter": token, "matches": True}
        for key, value in expected.items():
            if report.get(key) != value or (isinstance(value, bool) and report.get(key) is not value):
                problems.append(f"{step} browser {key} mismatch")
    if baseline and len(reports) == len(STEPS):
        # Only claim deletion isolation when the real stock provider produced this evidence.
        deletion_isolation_observed = (browser_reports["verifyA"].get("idbBefore") is None
                                       and browser_reports["verifyB"].get("idbBefore") == plan["tokenB"])
    else:
        deletion_isolation_observed = False
    return {"status": "failed" if problems else "passed", "problems": problems,
            "deletionIsolationObserved": deletion_isolation_observed}


def _positive_number(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _nonnegative_integer(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _origin_entry(value, origin):
    if not isinstance(value, dict):
        return None
    for key, entry in value.items():
        if (isinstance(key, str) and key.rstrip("/") == origin.rstrip("/")
                and isinstance(entry, dict)
                and isinstance(entry.get("origin"), str)
                and entry["origin"].rstrip("/") == origin.rstrip("/")):
            return entry
    return None


def _validate_getter_calls(plan, calls, mode="full"):
    problems = []
    expected_stages = ("afterSeed",) if mode == "diagnostic" else ("afterSeed", "afterQuota", "afterDelete")
    expected = []
    for stage in expected_stages:
        expected.extend((stage, method, origin) for method, origin in zip(
            GETTER_METHODS, (None, plan["originA"], plan["originA"], plan["originB"], plan["originB"])))
    if not isinstance(calls, list) or len(calls) != len(expected):
        return ["WebStorage getter callback traces have wrong length or type"]
    for index, (call, (stage, method, origin)) in enumerate(zip(calls, expected)):
        if not isinstance(call, dict):
            problems.append(f"getter call {index} is malformed")
            continue
        if (call.get("stage") != stage or call.get("method") != method
                or call.get("origin") != origin):
            problems.append(f"getter call {index} order or origin mismatch")
        if call.get("invoked") is not True or call.get("invocationOnMainLooper") is not True:
            problems.append(f"getter call {index} was not invoked on main looper")
        if call.get("delivered") is not True or call.get("timedOut") is not False:
            problems.append(f"getter call {index} callback was not delivered")
        if call.get("callbackOnMainLooper") is not True:
            problems.append(f"getter call {index} callback was not delivered on main looper")
    return problems


def _validate_getter_values(plan, calls):
    problems = []
    maps = {}
    for stage in ("afterSeed", "afterQuota", "afterDelete"):
        group = [call for call in calls if isinstance(call, dict) and call.get("stage") == stage]
        if len(group) != 5:
            problems.append(f"{stage} getter values missing")
            continue
        origins_map = group[0].get("value")
        if not isinstance(origins_map, dict):
            problems.append(f"{stage} origins result is not a map")
        else:
            maps[stage] = origins_map
        for idx, origin_name in ((1, "originA"), (3, "originB")):
            usage, quota = group[idx].get("value"), group[idx + 1].get("value")
            if not _nonnegative_integer(quota):
                problems.append(f"{stage} {origin_name} quota is not a nonnegative integer")
            if not _nonnegative_integer(usage):
                problems.append(f"{stage} {origin_name} usage is not a nonnegative integer")
            if stage != "afterDelete" and origin_name == "originA" and _nonnegative_integer(usage) and usage <= 0:
                problems.append(f"{stage} originA usage is not positive")
            if stage != "afterDelete" and origin_name == "originB" and _nonnegative_integer(usage) and usage <= 0:
                problems.append(f"{stage} originB usage is not positive")
            if stage == "afterDelete" and origin_name == "originA" and usage != 0:
                problems.append("deleted origin A usage is not zero")
            entry = _origin_entry(origins_map, plan[origin_name])
            if entry is None and not (stage == "afterDelete" and origin_name == "originA"):
                problems.append(f"{stage} origins map omits or misidentifies {origin_name}")
            elif entry is not None:
                if not _nonnegative_integer(entry.get("usage")) or not _nonnegative_integer(entry.get("quota")):
                    problems.append(f"{stage} {origin_name} map metadata is not nonnegative integer bytes")
                if stage == "afterDelete" and origin_name == "originA" and entry.get("usage") != 0:
                    problems.append("afterDelete origins map retains nonzero A usage")
                if entry.get("usage") != usage:
                    problems.append(f"{stage} {origin_name} usage getter/map mismatch")
                if entry.get("quota") != quota:
                    problems.append(f"{stage} {origin_name} quota getter/map mismatch")
    before_map = maps.get("afterSeed")
    quota_map = maps.get("afterQuota")
    if isinstance(before_map, dict) and isinstance(quota_map, dict):
        for origin_name in ("originA", "originB"):
            before, after = _origin_entry(before_map, plan[origin_name]), _origin_entry(quota_map, plan[origin_name])
            if before is not None and after is not None and before.get("quota") != after.get("quota"):
                problems.append(f"setQuotaForOrigin changed {origin_name} quota")
    after_delete = maps.get("afterDelete")
    if isinstance(after_delete, dict):
        b_entry = _origin_entry(after_delete, plan["originB"])
        if b_entry is None:
            problems.append("afterDelete origins map omits B")
        elif not _positive_number(b_entry.get("usage")):
            problems.append("afterDelete B map usage is not positive")
    return problems


def run_origin_storage_scenario(device, out, fixture_server, base_url, *, expected_provider,
                                timeout=SCENARIO_TIMEOUT_SECONDS, nonce=None, mode="full"):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    nonce = nonce or secrets.token_hex(8)
    if mode not in ("diagnostic", "full"):
        raise ValueError("mode must be diagnostic or full")
    started = time.monotonic()
    limit = max(0, min(float(timeout), SCENARIO_TIMEOUT_SECONDS))
    deadline = started + limit
    phases, browser_reports, error = {}, {}, None
    try:
        with waydroid.fixtures(device) as (other_base_url, other_server):
            plan = _plan(base_url, other_base_url, nonce)
            url_a, url_b = urllib.parse.urlsplit(base_url), urllib.parse.urlsplit(other_base_url)
            if url_a.hostname != url_b.hostname or url_a.port == url_b.port:
                raise RuntimeError("origin fixtures must use the same host and different ports")
            device.force_stop(FRAMEWORK_PACKAGE)
            path = f"/sdcard/Android/data/{FRAMEWORK_PACKAGE}/files/origin-storage-{nonce}.json"
            removal = device.adb("shell", "rm", "-f", path, timeout=3, check=False)
            if removal.returncode:
                raise RuntimeError("cannot remove stale origin storage activity result")
            activity_plan = {**plan["urls"], "originA": plan["originA"], "originB": plan["originB"]}
            extras = {"runId": nonce, "profileSuffix": plan["profileSuffix"],
                      "expectedProvider": expected_provider, "mode": mode,
                      "plan": json.dumps(activity_plan, separators=(",", ":"))}
            command = ["shell", "am", "start", "-W", "-f", "0x18000000", "-n", COMPONENT]
            for key, value in extras.items():
                command += ["--es", key, value]
            launch = device.adb(*command, timeout=min(20, max(1, int(deadline-time.monotonic()))), check=False)
            raw = launch.stdout + launch.stderr
            (out / "start.txt").write_text(raw)
            if launch.returncode or "Error:" in raw:
                raise RuntimeError(f"origin storage launch failed: {raw.strip()}")
            while time.monotonic() < deadline:
                read = device.adb("shell", "cat", path,
                                  timeout=min(3, max(1, int(deadline-time.monotonic()))), check=False)
                try:
                    result = json.loads(read.stdout)
                    if isinstance(result, dict) and result.get("runId") == nonce and result.get("status") in ("passed", "failed"):
                        phases["full"] = result
                        (out / "activity.json").write_text(json.dumps(result, indent=2) + "\n")
                        break
                except (ValueError, TypeError):
                    pass
                time.sleep(min(.15, max(0, deadline-time.monotonic())))
            waiter = getattr(waydroid, "wait_for_origin_storage_report")
            for step in (STEPS[:2] if mode == "diagnostic" else STEPS):
                owner = other_server if step.endswith("B") else fixture_server
                browser_reports[step] = waiter(owner, nonce + "-" + step,
                                                timeout=max(0, min(3, (deadline-time.monotonic()) / len(STEPS))))
    except Exception as exc:
        error = str(exc)
        plan = _plan(base_url, base_url + "/other", nonce)
    finally:
        try:
            device.force_stop(FRAMEWORK_PACKAGE)
        except Exception:
            pass
    activity = phases.get("full", {})
    callbacks = activity.get("calls", []) if isinstance(activity, dict) else []
    problems = []
    problems.extend(_validate_getter_calls(plan, callbacks, mode))
    if mode == "full":
        problems.extend(_validate_getter_values(plan, callbacks))
    events = activity.get("events", []) if isinstance(activity, dict) else []
    for step in (("seedA", "seedB") if mode == "diagnostic" else STEPS):
        if not any(isinstance(event, dict) and event.get("event") == "pageFinished" and event.get("value") == plan["urls"][step] for event in events):
            problems.append(f"{step} exact URL was not observed")
        if not any(isinstance(event, dict) and event.get("event") == "title" and event.get("value") == "ORIGIN_STORAGE:" + step + ":PASS" for event in events):
            problems.append(f"{step} exact title was not observed")
    if mode == "diagnostic":
        problems.extend(_validate_activity(plan, activity, expected_provider))
        for step, observed in browser_reports.items():
            if not isinstance(observed, dict) or observed.get("runId") != nonce + "-" + step:
                problems.append(f"{step} fixture state was not observed")
        checks = {"status": "failed" if problems else "passed", "problems": [],
                  "deletionIsolationObserved": False}
    else:
        checks = _validate(plan, activity, browser_reports, expected_provider)
    checks["problems"].extend(problems)
    if problems:
        checks["status"] = "failed"
    if error:
        checks["problems"].append(error)
        checks["status"] = "failed"
    report = {"status": checks["status"], "scenario": "webstorage-same-host-different-port-origins", "mode": mode,
              "expectedProvider": expected_provider, "plan": plan, "checks": checks,
              "activityResults": phases, "browserFixtureEvidence": browser_reports,
              "elapsedSeconds": round(time.monotonic()-started, 3), "deadlineSeconds": limit}
    (out / "storage-origin-scenario-result.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def _validate_activity(plan, activity, expected_provider):
    problems = []
    if not isinstance(activity, dict):
        return ["activity result missing"]
    for key, expected in (("runId", plan["runId"]), ("profileSuffix", plan["profileSuffix"]),
                          ("provider", expected_provider), ("expectedProvider", expected_provider),
                          ("status", "passed")):
        if activity.get(key) != expected:
            problems.append(f"activity {key} mismatch")
    pid = activity.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        problems.append("activity PID missing or invalid")
    if activity.get("exception"):
        problems.append("activity reported exception")
    if activity.get("process") != FRAMEWORK_PACKAGE + ":origin_storage":
        problems.append("activity process mismatch")
    return problems

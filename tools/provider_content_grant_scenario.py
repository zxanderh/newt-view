"""Verify Android URI grants against an independent non-exported fixture app."""
import json
import re

OWNER = "dev.geckowebview.externalhostb"
GRANT_COMPONENT = OWNER + "/dev.geckowebview.externalhost.ContentFixtureGrantInstrumentation"
FRAMEWORK = "dev.geckowebview.frameworkhost"
FRAMEWORK_COMPONENT = FRAMEWORK + "/.ProviderLocalContentInstrumentation"
BODY = "external content provider 世界"


def uris(token):
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ValueError("Invalid content fixture token")
    base = f"content://{OWNER}.inlinefixtures/grant/{token}/page/"
    return base + "index.html", base + "relative.png"


def revoke(device, token, out, label):
    uris(token)
    result = device.run_instrumentation(OWNER, GRANT_COMPONENT, {"token": token, "action": "revoke"}, out, label, 18)
    error = grant_error(result, token, "revoke")
    if not result.get("passed") or error:
        raise RuntimeError(error or "Content fixture instrumentation failed")
    return result


def grant_error(result, token, action):
    page, image = uris(token)
    expected_operations = [{"operation": "revoke" if action == "revoke" else "grant", "uri": uri}
                           for uri in (page,) + ((image,) if action != "page" else ())]
    if (result.get("status") != "passed" or result.get("action") != action or result.get("token") != token
            or result.get("targetPackage") != FRAMEWORK or result.get("mode") != "read"
            or result.get("pageUri") != page or result.get("imageUri") != image
            or result.get("attempted") != expected_operations):
        return f"Content fixture {action} failed: {result.get('detail', 'incomplete grant evidence')}"


def validate_phase(result, action, page, callbacks):
    opened, image = action != "revoke", action == "both"
    if result.get("pageGrant") is not opened or result.get("imageGrant") is not image:
        return [f"{action} did not expose the exact Android permissions"]

    errors = []
    view = result.get("externalContent", {})
    document = view.get("document", {})
    if view.get("url") != page or view.get("originalUrl") != page:
        errors.append(f"{action} app URL mismatch")
    if opened:
        expected = {
            "href": page, "url": page, "baseURI": page, "origin": "content://", "realmOrigin": "null",
            "text": BODY, "imageComplete": True, "imageNaturalWidth": 1 if image else 0,
        }
        if document != expected or view.get("callbackUrl") != page:
            errors.append(f"{action} content page or relative image mismatch")
    elif document.get("text") or document.get("imageNaturalWidth") != 0:
        errors.append("revoked content produced visible private data")

    kinds = [event.get("kind", "") for event in callbacks]
    if (not callbacks or any(event.get("url") != page
                            or event.get("owner") is not True or event.get("onUi") is not True
                            for event in callbacks)):
        errors.append(f"{action} callback URL, WebView or Looper mismatch")
    elif opened and kinds != ["pageStarted", "pageFinished"]:
        errors.append(f"{action} content start/finish mismatch")
    elif not opened and kinds != ["pageStarted", "pageError:-1", "pageFinished"]:
        errors.append("revoked content callback sequence mismatch")
    return errors


def run(device, token, extras, out, label):
    page, image = uris(token)
    evidence = device.run_instrumentation(FRAMEWORK, FRAMEWORK_COMPONENT,
        {**extras, "externalContentToken": token}, out, f"{label}-load", 60)
    phases, callbacks = evidence.get("phases", {}), evidence.get("callbacks", [])
    errors = []
    if not evidence.get("passed"):
        errors.append(evidence.get("detail", "Content fixture instrumentation failed"))
    for action in ("page", "both", "revoke"):
        phase = phases.get(action, {})
        error = grant_error(phase.get("grant", {}), token, action)
        if error:
            errors.append(error)
        else:
            errors.extend(validate_phase(phase, action, page, [event for event in callbacks if event.get("phase") == action]))
    cleanup_error = grant_error(evidence.get("grantCleanup", {}), token, "revoke")
    if cleanup_error:
        errors.append(cleanup_error)
    result = {"status": "failed" if errors else "passed", "passed": not errors,
              "checks": {"contentGrants": {"passed": not errors, "errors": errors}}, "phases": phases,
              "pageUri": page, "imageUri": image, "callbacks": callbacks,
              "grantCleanup": evidence.get("grantCleanup")}
    (out / f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result

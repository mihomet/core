"""Shared compatibility policy for raw-log attachment and signed publication."""
import hashlib
import json
import re

from client_release import validate_core_update_trust

MANDATORY_SUITES = {
    "org.mihomet.app.ConfigGeneratorOnDeviceSmokeTest": 3,
    "org.mihomet.app.CoreProbeInstrumentedTest": 2,
    "org.mihomet.app.XrayCoreValidationInstrumentedTest": 1,
}
REGRESSION_SUITES = {
    "org.mihomet.app.ConverterCoreValidationInstrumentedTest": 1,
    "org.mihomet.app.CoreCompatibilityInstrumentedTest": 4,
}
# From client scripts/ci/android-tests.json: standalone native suites for the
# capability-enabled image plus the on-device config generator contract.
STABLE_CORE_SUITES = {
    **MANDATORY_SUITES, **REGRESSION_SUITES,
    "org.mihomet.app.CoreAndroidAdmissionInstrumentedTest": 2,
    "org.mihomet.app.CoreAndroidOwnershipInstrumentedTest": 1,
    "org.mihomet.app.CoreAndroidProfileInstrumentedTest": 3,
    "org.mihomet.app.RootShellInitializationInstrumentedTest": 1,
}
ROLES = ("stable", "regression")
APIS = (26, 35)
APK_NAMES = {"app-x86_64-debug.apk", "app-debug-androidTest.apk"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def candidate_digest(manifest):
    candidate = {key: value for key, value in manifest.items() if key != "compatibility"}
    return digest(json.dumps(candidate, sort_keys=True, separators=(",", ":")).encode())


def uses_core_matrix(role, client):
    return role == "stable" and tuple(map(int, client["version"].split("."))) >= (1, 4, 0)


def require_suites(result, role, client=None):
    if not isinstance(result, dict) or set(result) != {"run", "passed", "skipped", "suites"}:
        raise ValueError("Missing or malformed Android test counts")
    if any(type(result[key]) is not int or result[key] < 0 for key in ("run", "passed", "skipped")):
        raise ValueError("Android test counts must be nonnegative integers")
    suites = result["suites"]
    if not isinstance(suites, dict) or not suites:
        raise ValueError("Android suite results are required")
    for counts in suites.values():
        if (not isinstance(counts, dict) or set(counts) != {"passed", "skipped"}
                or any(type(value) is not int or value < 0 for value in counts.values())):
            raise ValueError("Malformed Android suite counts")
    if (any(result[key] != sum(counts[key] for counts in suites.values()) for key in ("passed", "skipped"))
            or not 0 < result["passed"] <= result["run"] <= result["passed"] + result["skipped"]):
        raise ValueError("Android totals disagree with suite counts")
    mandatory = dict(MANDATORY_SUITES)
    if role == "regression":
        mandatory.update(REGRESSION_SUITES)
    if client and uses_core_matrix(role, client):
        mandatory.update(STABLE_CORE_SUITES)
    for suite, minimum in mandatory.items():
        counts = suites.get(suite, {})
        if counts.get("passed", 0) < minimum or counts.get("skipped", 0):
            raise ValueError(f"Mandatory Android suite missing, incomplete or skipped: {suite}")
    if role == "regression" and (result["passed"] < 57 or result["run"] < 58):
        raise ValueError("Pinned regression client must retain its 58-test run (at least 57 passes)")


def validate_compatibility(manifest):
    clients = validate_core_update_trust(manifest)
    compatibility = manifest.get("compatibility")
    reports = compatibility.get("android") if isinstance(compatibility, dict) else None
    if not isinstance(reports, list) or len(reports) != len(ROLES) * len(APIS):
        raise ValueError("Compatibility evidence must contain all four Android reports")
    seen, client_apks = set(), {}
    for report in reports:
        if not isinstance(report, dict):
            raise ValueError("Malformed Android compatibility report")
        role, api = report.get("clientRole"), report.get("api")
        if not isinstance(role, str) or role not in ROLES or type(api) is not int or api not in APIS:
            raise ValueError("Unknown compatibility client/API")
        if (role, api) in seen:
            raise ValueError("Duplicate Android compatibility report")
        seen.add((role, api))
        if (type(report.get("schema")) is not int or report["schema"] != 1
                or report.get("client") != clients[role] or report.get("abi") != "x86_64"
                or report.get("candidateManifestSha256") != candidate_digest(manifest)):
            raise ValueError("Compatibility report does not match the candidate/client/ABI")
        apks = report.get("apks")
        if not isinstance(apks, dict) or set(apks) != APK_NAMES:
            raise ValueError("Missing smoke APK hashes")
        hashes = [report.get("logSha256"), *apks.values()]
        if any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value) for value in hashes):
            raise ValueError("Malformed compatibility log/APK hashes")
        if role in client_apks and apks != client_apks[role]:
            raise ValueError("Both Android APIs must test the same client APKs")
        client_apks[role] = apks
        require_suites(report.get("tests"), role, clients[role])
    return clients

"""Inside an isolated E0-33 ops process only. No listener, worker or external connector."""
from contextlib import contextmanager, redirect_stdout
import hashlib
import io
import json
import os
import re
import sys
import traceback

REGISTER = "crm.api.connector.ensure_gateway_client"
CRM_HOOKS = (
    "crm.fcrm.doctype.fcrm_settings.fcrm_settings.after_migrate",
    REGISTER,
    "crm.api.whatsapp.add_roles",
    "crm.install.add_default_scripts",
    "crm.install.add_web_form_custom_fields",
    "crm.domain_enrichment.install.seed_default_rules_and_mappings",
    "crm.install.add_assignment_index",
)
GUARD = "saures_crm.gateway.protect_migration"
SAURES = "saures_crm.install.after_migrate"
ORDER = [GUARD, *(hook for hook in CRM_HOOKS if hook != REGISTER), SAURES]


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def validate_profile(site, cfg, owner, clone):
    origin = cfg.get("saures_migration_seed", "")
    digest = hashlib.sha256(owner.encode()).hexdigest()
    require(site == "saures-test.localhost" and cfg.get("saures_b01") == 1
            and cfg.get("saures_catalog_test_mode") == 1 and not cfg.get("saures_qualification")
            and cfg.get("saures_local_owner") == owner and "mcp_gateway_url" not in cfg
            and cfg.get("disable_scheduler") == cfg.get("pause_scheduler") == 1
            and cfg.get("saures_telephony_network") == cfg.get("saures_messenger_network") == 0
            and re.fullmatch("qa11[a-f0-9]{8}", cfg.get("saures_migration_tag", ""))
            and re.fullmatch("[a-f0-9]{64}", origin) and (origin != digest) is clone,
            "Only an isolated rehearsal site is eligible")


def checked_site(clone):
    sys.path.insert(0, "/opt/saures")
    import ops
    cfg = ops.verify_marker()
    validate_profile(ops.SITE, cfg, ops.owner(), clone)
    os.chdir(ops.SITES)
    return ops, cfg["saures_migration_tag"]


def check_hooks(result):
    hooks = result["hooks"]
    require(not result["gateway_observed"] and not result["gateway_configured"]
            and result["counts"]["total"] == 0 and not any(result["counts"].values()), "Unexpected connector")
    require(len(hooks["denial_overrides"]) == 8 and all(hooks["denial_overrides"].values())
            and len(hooks["guards"]) == 3 and all(hooks["guards"].values())
            and all(hooks[name]["ordered"] for name in ("after_install", "after_migrate")),
            "Hook contract changed")


def inspect_copy(check, clone):
    ops, tag = checked_site(clone)
    module = {"__name__": "probe"}
    exec(check, module)
    frappe = ops.connect()
    try:
        from saures_crm import gateway
        import crm
        require(frappe.__version__ == "16.67.1+saures.2" and crm.__version__ == "16.10.0",
                "Version drift")
        ops.require_no_gateway(frappe)
        result = module["inspect_site"](frappe)
        check_hooks(result)
        require(tuple(frappe.get_hooks("after_migrate", app_name="crm")) == CRM_HOOKS,
                "Unexpected CRM lifecycle")
        try:
            gateway.protect_migration()
        except RuntimeError as error:
            require(str(error).startswith("E0-33:"), "Unexpected migration refusal")
        else:
            raise RuntimeError("Ordinary migration must remain blocked")
        party = frappe.db.get_value("Saures Counterparty", {"display_name": tag}, "name")
        comments = frappe.get_all("Comment", filters={"reference_doctype": "Saures Counterparty",
                                  "reference_name": party, "comment_type": "Comment"}, pluck="content")
        require(party and sorted(text for text in comments if text.startswith("page-check-")) ==
                [f"page-check-{i:02d}" for i in range(27)], "Incomplete timeline markers")
        identities = [tag + suffix + "@example.test" for suffix in ("-staff", "-visitor")]
        roles = [sorted(frappe.get_roles(user)) for user in identities]
        require({"System Manager", "Sales Manager", "Sales User"} <= set(roles[0])
                and "System Manager" not in roles[1], "Role drift")
        rights = [[bool(frappe.has_permission(dt, "read", user=user))
                   for dt in ("Saures Counterparty", "CRM Deal", "CRM Lead")] for user in identities]
        require(all(rights[0]) and not any(rights[1]), "Unexpected CRM permissions")
        print(json.dumps(dict(guards=3, denials=8, clients=0, ordinary_migration_blocked=True,
                              roles_sha256=hashlib.sha256(json.dumps(roles).encode()).hexdigest(),
                              permissions=rights)))
    finally:
        frappe.db.rollback()
        frappe.destroy()


@contextmanager
def local_migration_hooks(hooks):
    """Use a process-local CRM hook list. No change to Frappe or the SAURES protections."""
    original = hooks.after_migrate
    require(isinstance(original, list) and tuple(original) == CRM_HOOKS, "Unknown CRM hook list")
    hooks.after_migrate = [name for name in original if name != REGISTER]
    try:
        yield
    finally:
        hooks.after_migrate = original


FLOW_SHA256 = "ff3d70d224ea5434c01815b7d1ee717fb44fe4847d0186a79cd870bd8629b303"


def flow_difference(expected, actual, path="Flow"):
    """Check every published field, including child order and multiplicity."""
    if path == "Flow.content":
        # Unlike child documents, JSON blocks have no extra database metadata.
        return None if json.dumps(expected, sort_keys=True) == json.dumps(actual, sort_keys=True) else path
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return path
        for key, value in expected.items():
            field = path + "." + key
            if key not in actual:
                return field
            mismatch = flow_difference(value, actual[key], field)
            if mismatch:
                return mismatch
    elif isinstance(expected, list):
        if not isinstance(actual, list) or len(expected) != len(actual):
            return path
        for i, (value, existing) in enumerate(zip(expected, actual)):
            mismatch = flow_difference(value, existing, f"{path}[{i}]")
            if mismatch:
                return mismatch
    elif expected != actual and not (expected == "" and actual is None):
        return path
    return None


@contextmanager
def stable_flow(frappe, audit):
    """B01 copy only. Supply the missing timestamp to Frappe's normal freshness check."""
    from pathlib import Path
    from frappe.modules import import_file
    target = Path(frappe.__file__).resolve().parent / "flow/workspace/flow/flow.json"
    original = import_file.read_doc_from_file

    def read(path):
        doc = original(path)
        if Path(path).resolve() != target:
            return doc
        raw = target.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == FLOW_SHA256 and json.loads(raw) == doc
                and doc["doctype"] == "Workspace" and doc["name"] == "Flow" and "modified" not in doc,
                "Unexpected Flow definition")
        existing = frappe.get_doc("Workspace", "Flow").as_dict()
        expected = dict(doc)
        from frappe.desk.doctype.workspace.workspace import sanitize_content
        expected["content"] = json.loads(sanitize_content(doc["content"]))
        saved = dict(existing, content=json.loads(existing["content"]))
        audit["difference"] = flow_difference(expected, saved)
        require(not audit["difference"] and existing.get("modified"), "Flow differs from standard")
        audit["matched"] = True
        return dict(doc, modified=existing["modified"])

    import_file.read_doc_from_file = read
    try:
        yield
    finally:
        import_file.read_doc_from_file = original


def migrate_copy():
    ops, _ = checked_site(True)
    import frappe
    import crm
    from frappe.migrate import SiteMigration
    from crm import hooks
    require(frappe.__version__ == "16.67.1+saures.2" and crm.__version__ == "16.10.0", "Version drift")
    calls = []
    watched = set(ORDER) | {REGISTER}
    names = {name.rsplit(".", 1)[1] for name in watched}

    def trace(code, offset):
        # Watch only the known hooks after the first visit to each code object.
        if code.co_name in names:
            name = sys._getframe(1).f_globals.get("__name__", "") + "." + code.co_name
            if name in watched:
                calls.append(name)
                require(name != REGISTER, "Unexpected connector registration")
                return None
        return sys.monitoring.DISABLE

    flow = {}
    stage = "migrate"
    try:
        with redirect_stdout(io.StringIO()), local_migration_hooks(hooks), stable_flow(frappe, flow):
            monitor = sys.monitoring
            tool = monitor.PROFILER_ID
            monitor.use_tool_id(tool, "E0-33 hook order")
            try:
                monitor.register_callback(tool, monitor.events.PY_START, trace)
                monitor.set_events(tool, monitor.events.PY_START)
                SiteMigration().run(ops.SITE)
            finally:
                monitor.set_events(tool, 0)
                monitor.register_callback(tool, monitor.events.PY_START, None)
                monitor.free_tool_id(tool)
        stage = "validate"
        require(flow.get("matched"), "Missing Flow sync")
        require(calls == ORDER, "Unexpected migration calls")
        # A fresh process must see the original application hook declaration.
        frappe = ops.connect()
        try:
            frappe.clear_cache()
            ops.require_no_gateway(frappe)
        finally:
            frappe.destroy()
    except (Exception, SystemExit) as exc:
        # Keep database contents, exception messages and configuration out of the report.
        frames = traceback.extract_tb(exc.__traceback__)[-6:]
        print(json.dumps(dict(completed=False, stage=stage, flow=flow, error=type(exc).__name__, hooks=calls,
                              lines=[f.lineno for f in frames])))
        return
    print(json.dumps(dict(completed=True, hooks=calls, flow=flow)))


def legacy_calls(db, values, migrated):
    """Compare every original value, permitting only an empty, nullable UTC field."""
    columns = db.sql("SHOW COLUMNS FROM `tabCRM Call Log`")
    field = "saures_start_utc"
    indexes = [i for i, col in enumerate(columns) if col[0] == field]
    if not migrated:
        require(not indexes, "Expected a pre-UTC seed")
        return values
    require(len(indexes) == 1, "UTC field missing")
    i = indexes[0]
    require(columns[i][1] in ("datetime", "datetime(6)") and columns[i][2] == "YES"
            and values and all(row[i] is None for row in values), "Unexpected UTC conversion")
    props = db.get_value("Custom Field", dict(dt="CRM Call Log", fieldname=field),
                         ["fieldtype", "hidden", "read_only", "no_copy"])
    require(props and tuple(props) == ("Datetime", 1, 1, 1), "Unexpected UTC metadata")
    return type(values)(row[:i] + row[i+1:] for row in values)

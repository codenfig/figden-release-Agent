"""Run a locally configured Ditto Release Builder workflow."""
import re
from urllib.parse import urlsplit

HOST = "dashboard.dittomusic.com"
OPERATIONS = {"fill", "choose", "upload", "check", "click", "assert"}
UPLOAD_FIELDS = {"audio", "cover"}
STATUSES = {"submitted", "sent_to_stores", "live", "rejected"}


def require_dashboard(page):
    url = urlsplit(page.url)
    if url.scheme != "https" or url.netloc != HOST:
        raise ValueError("Finish signing in and return to the HTTPS Ditto dashboard")


def target(page, definition):
    require_dashboard(page)
    role, name = definition.get("role"), definition.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("A locator requires an exact visible name")
    if role:
        return page.get_by_role(role, name=name, exact=True)
    return page.get_by_label(name, exact=True)


def value_for(payload, path):
    value = payload
    for part in path.split("."):
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def validate_profile(profile):
    if not profile["draft_steps"]:
        raise ValueError("Configure at least one draft step")
    for step in profile["draft_steps"]:
        if step["op"] not in OPERATIONS:
            raise ValueError("Unsupported Ditto workflow operation")
        if step["op"] == "upload" and step.get("field") not in UPLOAD_FIELDS:
            raise ValueError("Only release audio and cover can be uploaded")
    if not profile["receipt"]["statuses"]:
        raise ValueError("Configure visible receipt statuses")
    if set(profile["receipt"]["statuses"].values()) - STATUSES:
        raise ValueError("Unsupported local receipt status")


def fill_draft(page, profile, payload):
    for step in profile["draft_steps"]:
        operation = step["op"]
        locator = target(page, step["target"])
        if operation == "assert":
            locator.wait_for(state="visible", timeout=10000)
        elif operation == "click":
            locator.click(timeout=10000)
        elif operation == "upload":
            locator.set_input_files(payload[step["field"]], timeout=10000)
        else:
            value = value_for(payload, step["field"]) if "field" in step else step["value"]
            if operation == "fill":
                locator.fill(str(value), timeout=10000)
            elif operation == "choose":
                locator.select_option(label=str(value), timeout=10000)
            elif operation == "check":
                if type(value) is not bool:
                    raise ValueError("A checkbox value must be true or false")
                locator.set_checked(value, timeout=10000)
        require_dashboard(page)


def verify_receipt(page, definition, payload):
    target(page, {"role": "heading", "name": payload["title"]}).wait_for(
        state="visible", timeout=15000,
    )
    status = target(page, definition["status"]).inner_text(timeout=10000).strip()
    text = target(page, definition["reference"]).inner_text(timeout=10000).strip()
    match = re.fullmatch(definition["reference_pattern"], text)
    if status not in definition["statuses"] or not match or not match.group("ref").strip():
        raise ValueError("Could not verify the release reference and status on this page")
    return definition["statuses"][status], match.group("ref").strip()


def run_workflow(page, profile, payload, resume=False):
    validate_profile(profile)
    if resume:
        input("Open the existing Ditto draft or release receipt, then press Enter. ")
    else:
        require_dashboard(page)
        fill_draft(page, profile, payload)
    print("Review the release in Ditto. Handle any terms, rights declarations or payments yourself.")
    print("Type VERIFY if you already submitted and are on its receipt page.")
    if not resume and profile.get("submit"):
        print("If the reviewed button only submits the release, type SUBMIT to click it once.")
    action = input("Action (Enter saves your place): ").strip()
    if action == "SUBMIT" and not resume and profile.get("submit"):
        target(page, profile["submit"]).click(timeout=10000)
        input("Open the resulting release details or receipt page, then press Enter. ")
    elif action != "VERIFY":
        return None
    return verify_receipt(page, profile["receipt"], payload)

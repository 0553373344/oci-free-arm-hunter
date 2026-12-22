#!/usr/bin/env python3
"""
Lightweight, zero-dependency Oracle Cloud Always Free A1.Flex launcher.
Uses only Python stdlib + `openssl` CLI (preinstalled on GitHub Actions ubuntu-latest and Termux).
"""
import base64
import email.message
import email.utils
import hashlib
import json
import os
import smtplib
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


def load_oci_config_from_file(path, profile="DEFAULT"):
    cfg = {}
    current = None
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                current = line[1:-1].strip()
                continue
            if current == profile and "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    return cfg


def load_config():
    # Prefer env vars (for GitHub Actions), fallback to ~/.oci/config
    if os.environ.get("OCI_USER_OCID") and os.environ.get("OCI_TENANCY_OCID"):
        return {
            "user": os.environ["OCI_USER_OCID"].strip(),
            "fingerprint": os.environ["OCI_FINGERPRINT"].strip(),
            "tenancy": os.environ["OCI_TENANCY_OCID"].strip(),
            "region": os.environ.get("OCI_REGION", "eu-frankfurt-1").strip(),
            "key_file": os.path.expanduser(os.environ.get("OCI_KEY_FILE", "~/.oci/oci_api_key.pem")),
        }
    return load_oci_config_from_file(os.path.expanduser("~/.oci/config"))


class OCIClient:
    def __init__(self, cfg):
        self.user = cfg["user"]
        self.fingerprint = cfg["fingerprint"]
        self.tenancy = cfg["tenancy"]
        self.region = cfg["region"]
        self.key_file = os.path.expanduser(cfg["key_file"])
        self.key_id = f"{self.tenancy}/{self.user}/{self.fingerprint}"

    def _sign(self, signing_string: str) -> str:
        proc = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", self.key_file],
            input=signing_string.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )
        return base64.b64encode(proc.stdout).decode("ascii")

    def request(self, method: str, host: str, path: str, query: dict = None, body=None):
        method_lower = method.lower()
        target = path
        if query:
            target = f"{path}?{urllib.parse.urlencode(query, doseq=True)}"
        url = f"https://{host}{target}"
        date = email.utils.formatdate(usegmt=True)

        headers = {"date": date, "host": host}
        signing_headers = ["(request-target)", "date", "host"]
        signing_lines = [
            f"(request-target): {method_lower} {target}",
            f"date: {date}",
            f"host: {host}",
        ]

        data = None
        if method.upper() in ("POST", "PUT", "PATCH"):
            data = b"" if body is None else json.dumps(body).encode("utf-8")
            sha = base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")
            headers["content-type"] = "application/json"
            headers["content-length"] = str(len(data))
            headers["x-content-sha256"] = sha
            signing_headers.extend(["x-content-sha256", "content-type", "content-length"])
            signing_lines.extend([
                f"x-content-sha256: {sha}",
                "content-type: application/json",
                f"content-length: {len(data)}",
            ])

        signature = self._sign("\n".join(signing_lines))
        headers["authorization"] = (
            f'Signature version="1",'
            f'headers="{" ".join(signing_headers)}",'
            f'keyId="{self.key_id}",'
            f'algorithm="rsa-sha256",'
            f'signature="{signature}"'
        )

        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = raw
            return e.code, parsed


def send_email_notification(subject: str, body_text: str):
    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "").strip()
    smtp_to = os.environ.get("SMTP_TO", smtp_user).strip()
    smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com").strip()
    smtp_port = int(os.environ.get("SMTP_PORT", "465"))

    if not (smtp_user and smtp_pass and smtp_to):
        print("SMTP not configured; skipping email notification.")
        return

    msg = email.message.EmailMessage()
    msg["From"] = smtp_user
    msg["To"] = smtp_to
    msg["Subject"] = subject
    msg.set_content(body_text)

    try:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=20) as srv:
            srv.login(smtp_user, smtp_pass)
            srv.send_message(msg)
        print(f"Email notification sent to {smtp_to}")
    except Exception as exc:
        print(f"WARNING: Failed to send email: {exc}")


def send_telegram_notification(text: str):
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not (bot_token and chat_id):
        print("Telegram not configured; skipping Telegram notification.")
        return

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            print(f"Telegram notification sent (HTTP {resp.status}).")
    except Exception as exc:
        print(f"WARNING: Failed to send Telegram notification: {exc}")


def disable_github_workflow():
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    wf_file = os.environ.get("WORKFLOW_FILE", "oci-arm.yml").strip()
    if not (token and repo and wf_file):
        return
    url = f"https://api.github.com/repos/{repo}/actions/workflows/{wf_file}/disable"
    req = urllib.request.Request(
        url,
        method="PUT",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "oci-free-arm-hunter",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            print(f"GitHub workflow '{wf_file}' disabled (HTTP {resp.status}).")
    except Exception as exc:
        print(f"WARNING: Could not disable workflow: {exc}")


def trigger_next_workflow_run():
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    wf_file = os.environ.get("WORKFLOW_FILE", "oci-arm.yml").strip()
    ref = os.environ.get("GITHUB_REF_NAME", "main").strip() or "main"
    if not (token and repo and wf_file):
        return
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "oci-free-arm-hunter",
    }
    # Avoid multiplying runs if another run is already queued/waiting
    try:
        qurl = f"https://api.github.com/repos/{repo}/actions/workflows/{wf_file}/runs?status=queued&per_page=5"
        qreq = urllib.request.Request(qurl, method="GET", headers=headers)
        with urllib.request.urlopen(qreq, timeout=15) as qresp:
            qdata = json.loads(qresp.read().decode("utf-8"))
            if qdata.get("total_count", 0) > 0:
                print("Another run is already queued; skipping duplicate dispatch.")
                return
    except Exception as exc:
        print(f"WARNING: Could not check queued runs: {exc}")

    url = f"https://api.github.com/repos/{repo}/actions/workflows/{wf_file}/dispatches"
    data = json.dumps({"ref": ref}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            print(f"Triggered next workflow run for '{wf_file}' on '{ref}' (HTTP {resp.status}).")
    except Exception as exc:
        print(f"WARNING: Could not trigger next workflow run: {exc}")


def get_public_subnet(cli, iaas, compartment_id):
    code, vcns = cli.request("GET", iaas, "/20160918/vcns", {"compartmentId": compartment_id})
    if code != 200:
        raise RuntimeError(f"Failed to list VCNs: HTTP {code} {vcns}")
    for v in vcns or []:
        _, subnets = cli.request("GET", iaas, "/20160918/subnets", {"compartmentId": compartment_id, "vcnId": v["id"]})
        for s in subnets or []:
            if not s.get("prohibitPublicIpOnVnic", False):
                return v, s
    return None, None


def get_ubuntu_image(cli, iaas, compartment_id, shape, preferred="24.04"):
    code, imgs = cli.request(
        "GET",
        iaas,
        "/20160918/images",
        {
            "compartmentId": compartment_id,
            "operatingSystem": "Canonical Ubuntu",
            "shape": shape,
            "sortBy": "TIMECREATED",
            "sortOrder": "DESC",
            "limit": "50",
        },
    )
    if code != 200 or not imgs:
        raise RuntimeError(f"Failed to list Ubuntu images: HTTP {code} {imgs}")
    for im in imgs:
        if preferred in im["displayName"] and "Minimal" not in im["displayName"]:
            return im
    for im in imgs:
        if preferred in im["displayName"]:
            return im
    return imgs[0]


def get_existing_a1_instances(cli, iaas, compartment_id):
    found = []
    code, insts = cli.request("GET", iaas, "/20160918/instances", {"compartmentId": compartment_id})
    if code != 200:
        raise RuntimeError(f"Failed to list instances: HTTP {code} {insts}")
    for i in insts or []:
        if i.get("lifecycleState") in ("TERMINATED", "TERMINATING"):
            continue
        if i.get("shape") == "VM.Standard.A1.Flex":
            found.append(i)
    return found


def wait_for_public_ip(cli, iaas, compartment_id, instance_id, timeout=180):
    deadline = time.time() + timeout
    while time.time() < deadline:
        code, inst = cli.request("GET", iaas, f"/20160918/instances/{instance_id}")
        state = inst.get("lifecycleState") if code == 200 and inst else "UNKNOWN"
        if state == "RUNNING":
            _, vas = cli.request(
                "GET",
                iaas,
                "/20160918/vnicAttachments",
                {"compartmentId": compartment_id, "instanceId": instance_id},
            )
            for va in vas or []:
                vnic_id = va.get("vnicId")
                if vnic_id:
                    vc, vnic = cli.request("GET", iaas, f"/20160918/vnics/{vnic_id}")
                    if vc == 200 and vnic and vnic.get("publicIp"):
                        return state, vnic.get("publicIp"), vnic.get("privateIp")
        if state in ("TERMINATED", "TERMINATING"):
            return state, None, None
        time.sleep(5)
    return "PROVISIONING", None, None


def main():
    cfg = load_config()
    cli = OCIClient(cfg)
    r = cli.region
    t = cli.tenancy
    iaas = f"iaas.{r}.oraclecloud.com"
    ident = f"identity.{r}.oraclecloud.com"

    vm_name = os.environ.get("VM_NAME", "hermes-free-arm").strip()
    boot_gb = min(int(os.environ.get("BOOT_VOLUME_GB", "50")), 200)
    ubuntu_ver = os.environ.get("UBUNTU_VERSION", "24.04").strip()
    run_minutes = float(os.environ.get("RUN_MINUTES", "20"))
    retry_delay = int(os.environ.get("RETRY_DELAY_SECONDS", "60"))
    allow_fallback_1_6 = os.environ.get("ALLOW_FALLBACK_1_6", "false").lower() == "true"

    ssh_pub = os.environ.get("SSH_PUBLIC_KEY", "").strip()
    if not ssh_pub:
        ssh_path = os.path.expanduser("~/.ssh/id_ed25519.pub")
        with open(ssh_path, "r", encoding="utf-8") as f:
            ssh_pub = f.read().strip()

    # Check if an A1 instance already exists -> disable workflow & exit cleanly
    existing = get_existing_a1_instances(cli, iaas, t)
    if existing:
        print(f"Found {len(existing)} existing A1.Flex instance(s); stopping.")
        for i in existing:
            sc = i.get("shapeConfig", {})
            print(f" - {i['displayName']} | {i['lifecycleState']} | OCPU={sc.get('ocpus')} RAM={sc.get('memoryInGBs')} GB")
        disable_github_workflow()
        return

    vcn, subnet = get_public_subnet(cli, iaas, t)
    if not subnet:
        print("ERROR: No public subnet found. Create a VCN with the VCN Wizard first.")
        sys.exit(1)

    shape = "VM.Standard.A1.Flex"
    img = get_ubuntu_image(cli, iaas, t, shape, preferred=ubuntu_ver)
    _, ads = cli.request("GET", ident, "/20160918/availabilityDomains", {"compartmentId": t})
    ad_list = [a["name"] for a in (ads or [])]

    configs_to_try = [(2.0, 12.0)]
    if allow_fallback_1_6:
        configs_to_try.append((1.0, 6.0))

    print(f"Region={r} | VCN={vcn['displayName']} | Subnet={subnet['displayName']}")
    print(f"Image={img['displayName']} | Boot={boot_gb} GB | Configs={configs_to_try}")
    print(f"ADs={ad_list} | RunLimit={run_minutes}m | Delay={retry_delay}s", flush=True)

    deadline = time.time() + (run_minutes * 60)
    attempt = 0
    total_requests = 0
    rate_limits = 0
    backoff = retry_delay

    while time.time() < deadline:
        attempt += 1
        for ocpus, mem in configs_to_try:
            for ad_idx, ad in enumerate(ad_list):
                if time.time() >= deadline:
                    break
                payload = {
                    "availabilityDomain": ad,
                    "compartmentId": t,
                    "displayName": vm_name,
                    "shape": shape,
                    "shapeConfig": {"ocpus": ocpus, "memoryInGBs": mem},
                    "sourceDetails": {
                        "sourceType": "image",
                        "imageId": img["id"],
                        "bootVolumeSizeInGBs": boot_gb,
                    },
                    "createVnicDetails": {
                        "subnetId": subnet["id"],
                        "assignPublicIp": True,
                    },
                    "metadata": {
                        "ssh_authorized_keys": ssh_pub,
                    },
                }
                ts = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
                total_requests += 1
                print(f"[{ts}] Attempt #{attempt} | {ad} | {int(ocpus)} OCPU / {int(mem)} GB", flush=True)
                code, resp = cli.request("POST", iaas, "/20160918/instances", body=payload)
                if code in (200, 201):
                    inst_id = resp["id"]
                    state, pub_ip, priv_ip = wait_for_public_ip(cli, iaas, t, inst_id)
                    summary = (
                        f"Oracle Cloud Always Free VM yaradıldı!\n\n"
                        f"Ad: {vm_name}\n"
                        f"Region: {r}\n"
                        f"AD: {ad}\n"
                        f"Parametrlər: {int(ocpus)} OCPU / {int(mem)} GB RAM / {boot_gb} GB disk\n"
                        f"OS: {img['displayName']}\n"
                        f"Status: {state}\n"
                        f"Public IP: {pub_ip}\n"
                        f"Private IP: {priv_ip}\n"
                        f"SSH: ssh ubuntu@{pub_ip}\n"
                    )
                    print("\n" + summary, flush=True)
                    send_email_notification(
                        f"Oracle Cloud VM hazır: {int(ocpus)} OCPU / {int(mem)} GB ({pub_ip})",
                        summary,
                    )
                    send_telegram_notification(summary)
                    disable_github_workflow()
                    return

                err_code = resp.get("code", "") if isinstance(resp, dict) else ""
                msg = resp.get("message", str(resp)) if isinstance(resp, dict) else str(resp)
                print(f"  HTTP {code} ({err_code}): {msg}", flush=True)

                if code == 429 or "TooManyRequests" in err_code:
                    rate_limits += 1
                    backoff = min(backoff + 30, 300)
                    print(f"  Rate limited; backing off {backoff}s...", flush=True)
                    time.sleep(backoff)
                elif code in (401, 403, 404, 400) and "capacity" not in msg.lower():
                    print("Hard error — exiting immediately.", flush=True)
                    send_telegram_notification(
                        f"❌ Oracle ARM Hunter xəta ilə dayandı ({r})\nHTTP {code} ({err_code}): {msg}"
                    )
                    sys.exit(1)
                else:
                    backoff = retry_delay
                    if ad_idx < len(ad_list) - 1 and time.time() < deadline:
                        time.sleep(8)

        remaining = deadline - time.time()
        if remaining <= 0:
            break
        sleep_s = min(backoff, max(5, int(remaining)))
        print(f"Sleeping {sleep_s}s before next round...", flush=True)
        time.sleep(sleep_s)

    target_text = "2 OCPU / 12 GB RAM" + (" (fallback: 1 OCPU / 6 GB)" if allow_fallback_1_6 else "")
    report = (
        f"⏳ Oracle ARM Hunter hesabatı ({r})\n"
        f"Dövr: {attempt} | Cəhd: {total_requests} | Rate limit: {rate_limits}\n"
        f"Hədəf: {target_text} / {boot_gb} GB disk\n"
        f"Nəticə: Hələ boş yer yoxdur (Out of host capacity).\n"
        f"Növbəti run avtomatik davam edəcək."
    )
    print(report, flush=True)
    send_telegram_notification(report)
    trigger_next_workflow_run()
    print("Run window finished without capacity. Next run dispatched.")


if __name__ == "__main__":
    main()

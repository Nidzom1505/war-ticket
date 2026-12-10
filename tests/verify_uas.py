"""
TicketWar – Automated End-to-End Verification Script (All 5 UAS Criteria + Document Spec).
Runs completely natively on Windows (NO Docker required!).
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def wait_ready(base_url: str, timeout: float = 25.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(f"{base_url}/admin/cluster/status", timeout=2)
            if r.status_code == 200:
                svcs = r.json()["services"]
                if all(svcs[s]["active_count"] >= 2 for s in ("auth", "catalog", "order", "ticket", "worker")):
                    # Also verify auth health through gateway
                    h = requests.get(f"{base_url}/api/health", timeout=2)
                    if h.status_code == 200:
                        return
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"Cluster at {base_url} failed to become ready in {timeout}s")


def main():
    tmp_root = Path(tempfile.mkdtemp(prefix="ticketwar_verify_"))
    data_pc1 = tmp_root / "pc1_data"
    data_pc2 = tmp_root / "pc2_data"

    env1 = os.environ.copy()
    env1["DATA_DIR"] = str(data_pc1)
    env1["PYTHONUNBUFFERED"] = "1"

    env2 = os.environ.copy()
    env2["DATA_DIR"] = str(data_pc2)
    env2["PYTHONUNBUFFERED"] = "1"

    pc1_url = "http://127.0.0.1:18080"
    pc2_url = "http://127.0.0.1:18090"

    p1 = subprocess.Popen(
        [sys.executable, "native_runner/cluster.py", "--role", "primary", "--port", "18080", "--internal-port", "18081", "--broker-port", "16380", "--replicas", "2"],
        cwd=str(PROJECT_ROOT),
        env=env1,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    p2 = None

    try:
        print("[0] Waiting for Primary Cluster (PC 1) on :18080 ...")
        wait_ready(pc1_url)
        print("    OK: 5 microservices x 2 replicas running natively without Docker!")

        # ── Check Document Bab 4.2: /internal/* blocked with HTTP 404 ──
        r_int = requests.get(f"{pc1_url}/internal/catalog/categories/1", timeout=5)
        assert r_int.status_code == 404, f"Expected 404 on /internal/*, got {r_int.status_code}"
        print("[DOC] /internal/* blocked at public gateway with HTTP 404 -> PASS")

        # ── UAS #1: Manual Scale to 2 -> Login -> Kill #1 & #2 -> Start #4 & #5 -> No Logout ──
        print("\n[UAS #1] Testing Manual Scale & Stateless Login ...")
        r_login = requests.post(f"{pc1_url}/api/auth/login", json={"username": "johndoe", "password": "user123"}, timeout=5)
        assert r_login.status_code == 200, f"Login failed: {r_login.text}"
        token = r_login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        served_before = r_login.headers.get("X-Server-ID")
        print(f"    Logged in via {served_before} (slots #1/#2)")

        # Switch: stop #1 & #2, start #4 & #5 (waits until #4 & #5 pass /health!)
        r_sw = requests.post(f"{pc1_url}/admin/cluster/uas1-preset", json={"preset": "switch_4_5"}, timeout=25)
        assert r_sw.status_code == 200, r_sw.text
        r_me = requests.get(f"{pc1_url}/api/auth/me", headers=headers, timeout=10)
        assert r_me.status_code == 200, f"Stateless /me failed after switching to #4/#5: {r_me.text}"
        served_after = r_me.headers.get("X-Server-ID")
        assert served_after in ("auth-4", "auth-5"), f"Expected auth-4 or auth-5, got {served_after}"
        print(f"    After killing #1&#2 and starting #4&#5 -> /api/auth/me 200 OK served by {served_after} (NO LOGOUT!)")

        # End-to-end order reservation processed by worker #4/#5
        r_res = requests.post(f"{pc1_url}/api/orders/reserve", headers=headers, json={"category_id": 1, "quantity": 1}, timeout=15)
        assert r_res.status_code == 202, f"Reserve failed: {r_res.text}"
        inv = r_res.json()["invoice_number"]
        order_done = False
        for _ in range(20):
            r_st = requests.get(f"{pc1_url}/api/orders/status/{inv}", headers=headers, timeout=3)
            if r_st.status_code == 200 and r_st.json().get("payment_status") == "paid":
                order_done = True
                break
            time.sleep(0.3)
        assert order_done, "Order was not processed by worker #4/#5"
        r_tick = requests.get(f"{pc1_url}/api/tickets/mine", headers=headers, timeout=5)
        assert r_tick.status_code == 200 and r_tick.json()["count"] >= 1
        print(f"    End-to-end order {inv} processed by worker #4/#5 & e-ticket issued -> PASS")

        # ── UAS #2: CDN Edge Cache HIT/MISS ──
        print("\n[UAS #2] Testing Edge CDN Cache (MISS -> HIT) ...")
        requests.post(f"{pc1_url}/admin/cdn/purge", timeout=5)
        r_c1 = requests.get(f"{pc1_url}/cdn/coldplay-stage.svg", timeout=5)
        r_c2 = requests.get(f"{pc1_url}/cdn/coldplay-stage.svg", timeout=5)
        assert r_c1.headers.get("X-Cache-Status") == "MISS", r_c1.headers
        assert r_c2.headers.get("X-Cache-Status") == "HIT", r_c2.headers
        ms1 = float(r_c1.headers.get("X-Response-Time-Ms", 0))
        ms2 = float(r_c2.headers.get("X-Response-Time-Ms", 0))
        print(f"    Poster CDN: 1st={r_c1.headers['X-Cache-Status']} ({ms1}ms) -> 2nd={r_c2.headers['X-Cache-Status']} ({ms2}ms)")
        r_a1 = requests.get(f"{pc1_url}/api/catalog/concerts", timeout=5)
        r_a2 = requests.get(f"{pc1_url}/api/catalog/concerts", timeout=5)
        assert r_a1.headers.get("X-Cache-Status") == "MISS" and r_a2.headers.get("X-Cache-Status") == "HIT"
        print(f"    Catalog API Cache: 1st={r_a1.headers['X-Cache-Status']} -> 2nd={r_a2.headers['X-Cache-Status']} -> PASS")

        # ── UAS #4: Dynamic Sharding (Auto Add & Auto Remove) ──
        print("\n[UAS #4] Testing Dynamic Sharding (Auto Scale-Out & Scale-In) ...")
        s0 = requests.get(f"{pc1_url}/api/orders/shards", timeout=5).json()
        print(f"    Initial shards: {s0['active_shard_count']} (orders={s0['total_orders']})")
        # Burst 24 orders so shard exceeds threshold (10) -> auto adds shard_3!
        requests.post(f"{pc1_url}/api/orders/shards/demo-burst", json={"count": 24}, timeout=15)
        s_out = requests.get(f"{pc1_url}/api/orders/shards", timeout=5).json()
        print(f"    After burst: {s_out['active_shard_count']} shards, distribution={[ (x['shard_id'], x['orders_count']) for x in s_out['shards'] ]}")
        assert s_out["active_shard_count"] >= 3, f"Expected auto scale-out to >=3 shards, got {s_out}"

        # Prune 22 orders -> auto removes back to 2 shards with 0% loss of remaining orders!
        before_prune_total = s_out["total_orders"]
        requests.post(f"{pc1_url}/api/orders/shards/demo-prune", json={"count": 22}, timeout=15)
        s_in = requests.get(f"{pc1_url}/api/orders/shards", timeout=5).json()
        print(f"    After prune: {s_in['active_shard_count']} shards, remaining orders={s_in['total_orders']} (expected {before_prune_total - 22})")
        assert s_in["active_shard_count"] == 2, f"Expected auto scale-in to 2 shards, got {s_in}"
        assert s_in["total_orders"] == before_prune_total - 22
        print("    Dynamic Sharding Auto Scale-Out & Scale-In -> PASS")

        # ── UAS #3: Autoscaling (Auto Scale-Out & Scale-In) ──
        print("\n[UAS #3] Testing Autoscaling (Auto Scale-Out & Auto Scale-In) ...")
        requests.post(f"{pc1_url}/admin/cluster/autoscaler", json={
            "enabled": True, "interval_sec": 2, "queue_scale_out": 5, "queue_scale_high": 15,
            "cooldown_checks": 2, "min_workers": 2, "max_workers": 6,
        }, timeout=5)
        # Ensure starting at 2 workers
        requests.post(f"{pc1_url}/admin/cluster/scale", json={"worker": 2, "order": 2}, timeout=5)
        time.sleep(1.5)
        # Inject load burst of 35 items with simulated delay so queue stays high long enough for autoscaler
        requests.post(f"{pc1_url}/admin/cluster/simulate-load", json={"count": 35, "worker_delay_ms": 200}, timeout=10)
        scaled_out = False
        peak_workers = 2
        for _ in range(12):
            st = requests.get(f"{pc1_url}/admin/cluster/status", timeout=5).json()
            wc = st["services"]["worker"]["active_count"]
            if wc > peak_workers:
                peak_workers = wc
                scaled_out = True
            if scaled_out and st["metrics"]["queue_length"] == 0:
                break
            time.sleep(1.2)
        assert scaled_out and peak_workers > 2, f"Autoscaler did not scale out (peak={peak_workers})"
        print(f"    Auto Scale-Out confirmed! Workers rose 2 -> {peak_workers}")

        # Now wait for idle cooldown -> Auto Scale-In!
        scaled_in = False
        final_workers = peak_workers
        for _ in range(20):
            st = requests.get(f"{pc1_url}/admin/cluster/status", timeout=5).json()
            wc = st["services"]["worker"]["active_count"]
            if wc < peak_workers:
                final_workers = wc
                scaled_in = True
                break
            time.sleep(1.5)
        assert scaled_in, f"Autoscaler did not scale in from {peak_workers}"
        print(f"    Auto Scale-In confirmed! Workers dropped {peak_workers} -> {final_workers} -> PASS")

        # ── UAS #5: Disaster Recovery (Entri PC 1 -> Sync -> Matikan PC 1 -> Cek Lengkap di PC 2) ──
        print("\n[UAS #5] Testing Disaster Recovery (PC 1 -> PC 2 Failover) ...")
        # Start Backup PC 2 on port 18090 with port-offset 1000 so BOTH PC 1 and PC 2 run simultaneously for live DRP Push Sync!
        p2 = subprocess.Popen(
            [sys.executable, "native_runner/cluster.py", "--role", "backup", "--port", "18090", "--internal-port", "18091", "--broker-port", "16390", "--port-offset", "1000", "--replicas", "2"],
            cwd=str(PROJECT_ROOT),
            env=env2,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        wait_ready(pc2_url)

        # Configure PC 1 -> PC 2 Peer URL and trigger live cross-node replication
        requests.post(f"{pc1_url}/admin/drp/config", json={"peer_url": pc2_url, "auto_sync": True, "interval_sec": 3}, timeout=5)
        r_reg = requests.post(f"{pc1_url}/api/auth/register", json={
            "username": "drp_test_user", "email": "drp@ticketwar.id", "password": "secret123", "role": "customer"
        }, timeout=10)
        assert r_reg.status_code == 201, r_reg.text
        r_sync = requests.post(f"{pc1_url}/admin/drp/sync-now", timeout=10)
        assert r_sync.status_code == 200, f"Live DRP sync failed: {r_sync.text}"

        snap_pc1 = requests.get(f"{pc1_url}/admin/drp/snapshot", timeout=5).json()
        pc1_users_count = len(snap_pc1["reference"]["users"])
        pc1_orders_total = sum(len(v["orders"]) for v in snap_pc1["sharded"]["shards"].values())
        pc1_checksum = snap_pc1["checksum"]

        # Shut down PC 1 completely!
        print(f"    PC 1 synced to PC 2 (users={pc1_users_count}, orders={pc1_orders_total}, checksum={pc1_checksum}). Shutting down PC 1...")
        try:
            requests.post(f"{pc1_url}/admin/cluster/shutdown", timeout=3)
        except Exception:
            pass
        p1.wait(timeout=10)
        p1 = None
        time.sleep(0.5)

        # Verify PC 1 is actually dead
        pc1_dead = False
        try:
            requests.get(f"{pc1_url}/api/health", timeout=1)
        except Exception:
            pc1_dead = True
        assert pc1_dead, "Expected PC 1 to be completely stopped"

        # Verify PC 2 has 100% identical data AND old JWT token from PC 1 STILL WORKS without re-login!
        r_me2 = requests.get(f"{pc2_url}/api/auth/me", headers=headers, timeout=5)
        assert r_me2.status_code == 200 and r_me2.json()["node_role"] == "backup"
        r_login_drp = requests.post(f"{pc2_url}/api/auth/login", json={"username": "drp_test_user", "password": "secret123"}, timeout=5)
        assert r_login_drp.status_code == 200, f"Replicated user login failed on PC 2: {r_login_drp.text}"
        snap_pc2 = requests.get(f"{pc2_url}/admin/drp/snapshot", timeout=5).json()
        pc2_orders_total = sum(len(v["orders"]) for v in snap_pc2["sharded"]["shards"].values())
        assert pc2_orders_total == pc1_orders_total, f"Order mismatch: PC1={pc1_orders_total} vs PC2={pc2_orders_total}"
        assert snap_pc2["checksum"] == pc1_checksum, f"Checksum mismatch: {snap_pc2['checksum']} vs {pc1_checksum}"
        print(f"    PC 1 DEAD -> PC 2 Failover verified! Checksum 100% identical ({pc2_orders_total} orders, user 'drp_test_user' login OK, old JWT from PC 1 STILL VALID) -> PASS")

        print("\n" + "=" * 68)
        print("  ALL 5 UAS CRITERIA + DOCUMENT ARCHITECTURE VERIFIED 100% PASS!")
        print("=" * 68)

    finally:
        for url in (pc1_url, pc2_url):
            try:
                requests.post(f"{url}/admin/cluster/shutdown", timeout=2)
            except Exception:
                pass
        for p in (p1, p2):
            if p and p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
        time.sleep(0.5)
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    main()

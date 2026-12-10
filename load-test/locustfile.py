"""
TicketWar – Locust Load Test (Microservices Routes, bisa dijalankan di Windows tanpa Docker!).
Jalankan: locust -f load-test/locustfile.py --host http://localhost:8080
"""
import random
from locust import HttpUser, between, task


class TicketWarUser(HttpUser):
    wait_time = between(0.5, 2.0)

    def on_start(self):
        res = self.client.post(
            "/api/auth/login",
            json={"username": "johndoe", "password": "user123"},
            name="/api/auth/login",
        )
        if res.status_code == 200:
            self.token = res.json().get("token", "")
        else:
            self.token = ""

    @property
    def _headers(self):
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    @task(3)
    def browse_catalog(self):
        self.client.get("/api/catalog/concerts", headers=self._headers, name="/api/catalog/concerts")

    @task(5)
    def reserve_ticket(self):
        cat_id = random.choice([1, 3])
        with self.client.post(
            "/api/orders/reserve",
            json={"category_id": cat_id, "quantity": 1},
            headers=self._headers,
            catch_response=True,
            name="/api/orders/reserve",
        ) as resp:
            if resp.status_code in (202, 400):
                resp.success()

    @task(2)
    def check_tickets(self):
        self.client.get("/api/tickets/mine", headers=self._headers, name="/api/tickets/mine")

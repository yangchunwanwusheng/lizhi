"""课堂演示，仅运行固定的本地SQLite事务和内存收件箱。没有用户代码、网络或成绩写入。"""
from contextlib import closing
from dataclasses import dataclass
import sqlite3
from typing import Literal

from proofpilot.domain.reference_examples import pending_delivery

Failure = Literal["between", "after", "lost", "none"]


class Interrupted(Exception):
    """在已选步骤触发一次故障。"""


@dataclass(frozen=True)
class Order:
    id: int


class Demo:
    def __init__(self, db, fault):
        self.db = db
        self.fault = fault
        self.messages = []
        self.log = []

    def transaction(self):
        return self.db

    def insert_order(self, order):
        self.db.execute("INSERT INTO orders VALUES (?)", (order.id,))
        self.log.append("写入订单")

    def enqueue_outbox(self, order_id):
        self.stop_at("between")
        self.db.execute("INSERT INTO outbox VALUES (?)", (order_id,))
        self.log.append("登记待发事件")

    def stop_at(self, point):
        if self.fault == point:
            raise Interrupted

    def send(self, key):
        self.messages.append(key)
        self.log.append("消息进入收件箱")
        self.stop_at("lost")

    def dispatch(self):
        for (key,) in self.db.execute("SELECT id FROM outbox").fetchall():
            self.send(key)
            with self.db:
                self.db.execute("DELETE FROM outbox WHERE id=?", (key,))
            self.log.append("记录送达回执")

    def state(self):
        return {
            "orders": self.db.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
            "pending": self.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0],
            "messages": len(self.messages),
            "unique": len(set(self.messages)),
        }


def experiment(method, fault):
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("CREATE TABLE orders(id INTEGER PRIMARY KEY); CREATE TABLE outbox(id INTEGER PRIMARY KEY);")
        app, order = Demo(db, fault), Order(42)
        try:
            if method == "outbox":
                pending_delivery(order, app)
                app.log.append("同一事务提交")
                app.stop_at("after")
                app.dispatch()
            elif method == "order_first":
                with db:
                    app.insert_order(order)
                app.log.append("订单提交")
                app.stop_at("between")
                app.send(order.id)
                app.stop_at("after")
            elif method == "message_first":
                app.send(order.id)
                app.stop_at("between")
                with db:
                    app.insert_order(order)
                app.log.append("订单提交")
                app.stop_at("after")
            else:
                raise ValueError("未知演示方式")
        except Interrupted:
            app.log.append("触发中断" + ("，未提交事务回滚" if fault == "between" and method == "outbox" else ""))
        before = app.state()
        steps = list(app.log)
        app.log.clear()
        app.fault = "none"
        app.dispatch()
        return {"method": method, "steps": steps, "before": before, "after": app.state(), "replay": app.log}


def compare_delivery(fault: Failure):
    return {"fault": fault, "order": 42, "runs": [
        experiment(method, fault) for method in ("order_first", "message_first", "outbox")
    ]}

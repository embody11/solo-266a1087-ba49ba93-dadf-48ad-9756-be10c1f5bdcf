"""Deterministic layer-2 switch network used by the fibre-cut drill.

Topology
--------

    T1                    T2                    T3
     |                     |                     |
    S1 ------- m12 ------- S2 ------- m23 ------- S3
     \                                         /
      `-------------- s13 (standby) -----------'

* ``m12`` and ``m23`` are the two main links of the chain.  Either one can
  be cut and restored independently.
* ``s13`` is the standby bypass between the two end switches.  It is
  physically up all the time but its two ports are BLOCKING while both main
  links are up.  As soon as *any* main link is down it becomes FORWARDING.
  The active topology is therefore always a tree: S1-S2-S3 when both main
  links are up, S1-S3-S2 when m23 is down, S1-S2 plus S1-S3 when m12 is
  down, and S1-S3 alone when both are down.  No forwarding loop can form.
* Every switch learns source MACs and forwards known unicast only to the
  learned port; unknown unicast, broadcast and multicast are flooded to all
  other FORWARDING ports.

Learning entries are stamped with the current *learning epoch*.  Every
fibre event (cut or restore) increments the epoch, so all previously learned
locations become stale at once, even on ports whose physical link is still
up.  A stale entry is ignored (treated as unknown and flooded), which is
what guarantees that the first frame after a switch always reaches the
still-reachable target instead of following an obsolete next hop.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

SWITCHES = ("S1", "S2", "S3")
TERMINALS = ("T1", "T2", "T3")

# terminal -> (access switch, access port)
TERMINAL_ATTACH = {
    "T1": ("S1", "t1"),
    "T2": ("S2", "t2"),
    "T3": ("S3", "t3"),
}

SWITCH_PORTS = {
    "S1": ("p1", "p2", "t1"),
    "S2": ("p1", "p2", "t2"),
    "S3": ("p1", "p2", "t3"),
}

# link -> endpoints.  Switch ports are written "Sx:py", terminals as "Tx".
LINKS = {
    "m12": ("S1:p1", "S2:p1"),
    "m23": ("S2:p2", "S3:p1"),
    "s13": ("S1:p2", "S3:p2"),
    "t1": ("T1", "S1:t1"),
    "t2": ("T2", "S2:t2"),
    "t3": ("T3", "S3:t3"),
}

MAIN_LINKS = ("m12", "m23")
STANDBY_LINK = "s13"

FORWARDING = "FORWARDING"
BLOCKING = "BLOCKING"
DOWN = "DOWN"



def _port_link(switch: str, port: str) -> Optional[str]:
    for link, endpoints in LINKS.items():
        for ep in endpoints:
            if ep == f"{switch}:{port}":
                return link
    return None


class SimulationError(RuntimeError):
    pass


@dataclass
class FrameRecord:
    frame_id: int
    src: str
    dst: Optional[str]
    type: str
    ingress_switch: str
    port_in: str
    routes: List[dict] = field(default_factory=list)
    target_routes: List[List[str]] = field(default_factory=list)
    delivered_to: List[str] = field(default_factory=list)
    target_receptions: int = 0
    flood_switches: List[str] = field(default_factory=list)
    flood_ports: List[str] = field(default_factory=list)
    flood_links: List[str] = field(default_factory=list)
    blocked_ports: List[str] = field(default_factory=list)
    down_ports: List[str] = field(default_factory=list)
    hops: List[dict] = field(default_factory=list)
    loops_prevented: int = 0
    stale_entries: List[dict] = field(default_factory=list)
    unreachable_reason: Optional[str] = None

    @property
    def path(self) -> List[str]:
        """Links used by the route that reached the target.

        Broadcast frames have no single destination, so their reach is
        reported as the flood range instead of a single path.
        """
        if self.type == "broadcast":
            return []
        if self.target_routes:
            return list(self.target_routes[0])
        if self.routes:
            return list(self.routes[0]["links"])
        return []

    def to_dict(self) -> dict:
        return {
            "frame_id": self.frame_id,
            "src": self.src,
            "dst": self.dst,
            "type": self.type,
            "ingress_switch": self.ingress_switch,
            "port_in": self.port_in,
            "path": self.path,
            "routes": [dict(r, links=list(r["links"]), switches=list(r["switches"]))
                       for r in self.routes],
            "target_routes": [list(r) for r in self.target_routes],
            "delivered_to": list(self.delivered_to),
            "target_receptions": self.target_receptions,
            "flood_switches": list(self.flood_switches),
            "flood_ports": list(self.flood_ports),
            "flood_links": list(self.flood_links),
            "blocked_ports": list(self.blocked_ports),
            "down_ports": list(self.down_ports),
            "hops": [dict(h) for h in self.hops],
            "loops_prevented": self.loops_prevented,
            "stale_entries": [dict(e) for e in self.stale_entries],
            "unreachable_reason": self.unreachable_reason,
        }


@dataclass
class Host:
    name: str
    mac: str
    access_switch: str
    access_port: str
    access_link: str
    received: List[int] = field(default_factory=list)


@dataclass
class Switch:
    name: str
    ports: List[str]
    mac_table: Dict[str, dict] = field(default_factory=dict)
    frames_in: int = 0
    frames_out: int = 0
    floods: int = 0


class Network:
    def __init__(self) -> None:
        self.main_up: Dict[str, bool] = {link: True for link in MAIN_LINKS}
        self.epoch = 0
        self.frame_counter = 0
        self.history: List[dict] = []
        self.events: List[dict] = []
        self.hosts: Dict[str, Host] = {
            name: Host(
                name=name,
                mac="02:00:00:00:00:0" + name[1],
                access_switch=TERMINAL_ATTACH[name][0],
                access_port=TERMINAL_ATTACH[name][1],
                access_link="t" + name[1],
            )
            for name in TERMINALS
        }
        self.switches: Dict[str, Switch] = {
            name: Switch(name=name, ports=list(SWITCH_PORTS[name]))
            for name in SWITCHES
        }

    # ------------------------------------------------------------------
    # topology
    # ------------------------------------------------------------------
    @property
    def standby_active(self) -> bool:
        return not all(self.main_up.values())

    def is_link_up(self, link: str) -> bool:
        if link in MAIN_LINKS:
            return self.main_up[link]
        return True

    def port_state(self, switch: str, port: str) -> str:
        link = _port_link(switch, port)
        if link is None:
            return DOWN
        if link in MAIN_LINKS:
            return FORWARDING if self.main_up[link] else DOWN
        if link == STANDBY_LINK:
            return BLOCKING if not self.standby_active else FORWARDING
        return FORWARDING

    def port_usable(self, switch: str, port: str) -> bool:
        return self.port_state(switch, port) == FORWARDING

    def active_components(self) -> List[List[str]]:
        """Connected components of the currently forwarding topology."""
        edges = []
        for link, (a, b) in LINKS.items():
            if not self.is_link_up(link):
                continue
            endpoints = set()
            for ep in (a, b):
                if ep.startswith("S") and ":" in ep:
                    sw, port = ep.split(":", 1)
                    if not self.port_usable(sw, port):
                        continue
                endpoints.add(ep)
            if len(endpoints) == 2:
                edges.append((a, b))
        # tiny union-find over switch nodes
        nodes = set(SWITCHES) | set(TERMINALS)
        parent = {n: n for n in nodes}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for a, b in edges:
            ra = find(a if a in nodes else a.split(":")[0])
            rb = find(b if b in nodes else b.split(":")[0])
            if ra != rb:
                parent[ra] = rb

        comps: Dict[str, List[str]] = {}
        for n in nodes:
            comps.setdefault(find(n), []).append(n)
        result = sorted((sorted(v) for v in comps.values()), key=lambda c: c[0])
        return result

    def _blocked_port_strings(self) -> List[str]:
        return [
            f"{sw}:{p}"
            for sw in SWITCHES
            for p in SWITCH_PORTS[sw]
            if self.port_state(sw, p) == BLOCKING
        ]

    def cut_main(self, link: str) -> dict:
        if link not in MAIN_LINKS:
            raise SimulationError(f"{link!r} is not a main link (m12/m23)")
        if not self.main_up[link]:
            raise SimulationError(f"{link} is already down")
        self.main_up[link] = False
        self._topology_changed()
        event = self._event("cut", link)
        self.events.append(event)
        return event

    def restore_main(self, link: str) -> dict:
        if link not in MAIN_LINKS:
            raise SimulationError(f"{link!r} is not a main link (m12/m23)")
        if self.main_up[link]:
            raise SimulationError(f"{link} is already up")
        self.main_up[link] = True
        self._topology_changed()
        event = self._event("restore", link)
        self.events.append(event)
        return event

    def _topology_changed(self) -> None:
        # Invalidate every learned location at once; see module docstring.
        self.epoch += 1

    def _event(self, kind: str, link: str) -> dict:
        return {
            "seq": len(self.events) + 1,
            "event": kind,
            "link": link,
            "main_links": dict(self.main_up),
            "standby_active": self.standby_active,
            "blocked_ports": self._blocked_port_strings(),
            "learning_epoch": self.epoch,
            "note": "all MAC entries invalidated (epoch++), first frame floods",
        }

    # ------------------------------------------------------------------
    # frames
    # ------------------------------------------------------------------
    def send_frame(self, src: str, dst: Optional[str], type_: str = "unicast") -> dict:
        if src not in self.hosts:
            raise SimulationError(f"unknown source terminal {src!r}")
        if type_ == "broadcast":
            dst = None
        else:
            type_ = "unicast"
            if dst is None:
                raise SimulationError("unicast frame needs a destination")
        if dst is not None and dst not in self.hosts:
            raise SimulationError(f"unknown destination terminal {dst!r}")

        self.frame_counter += 1
        record = FrameRecord(
            frame_id=self.frame_counter,
            src=src,
            dst=dst,
            type="broadcast" if dst is None else "unicast",
            ingress_switch=self.hosts[src].access_switch,
            port_in=self.hosts[src].access_port,
        )
        host = self.hosts[src]
        dst_mac = None if dst is None else self.hosts[dst].mac
        route = {"host": src, "links": [host.access_link], "switches": []}
        self._switch(
            record,
            record.ingress_switch,
            host.access_port,
            host.mac,
            dst_mac,
            dst,
            route,
            set(),
        )

        if dst is not None and not record.target_routes:
            components = self.active_components()
            src_component = next(
                (c for c in components if src in c), [src]
            )
            reachable = dst in src_component
            record.unreachable_reason = (
                "目标终端与源端不在同一连通分量（物理不可达）"
                if not reachable
                else "在可达拓扑中没有找到转发路径"
            )
        if dst is None:
            record.target_receptions = len(record.delivered_to)
        result = record.to_dict()
        self.history.insert(0, result)
        self.history = self.history[:100]
        return result

    def _usable_out_ports(self, switch: str, exclude: str) -> List[str]:
        return [
            p for p in SWITCH_PORTS[switch]
            if p != exclude and self.port_usable(switch, p)
        ]

    def _switch(
        self,
        record: FrameRecord,
        switch: str,
        in_port: str,
        src_mac: str,
        dst_mac: Optional[str],
        dst_name: Optional[str],
        route: dict,
        visited: Set[str],
    ) -> None:
        sw = self.switches[switch]
        sw.frames_in += 1
        visited = visited | {switch}
        route["switches"].append(switch)

        blocked = [
            f"{switch}:{p}" for p in SWITCH_PORTS[switch]
            if self.port_state(switch, p) == BLOCKING
        ]
        down = [
            f"{switch}:{p}" for p in SWITCH_PORTS[switch]
            if self.port_state(switch, p) == DOWN
        ]
        for item in blocked:
            if item not in record.blocked_ports:
                record.blocked_ports.append(item)
        for item in down:
            if item not in record.down_ports:
                record.down_ports.append(item)

        # 1. learn source MAC on ingress (always, for every frame)
        previous = sw.mac_table.get(src_mac)
        sw.mac_table[src_mac] = {"port": in_port, "epoch": self.epoch}
        if previous and previous.get("epoch") != self.epoch:
            learned_note = f"refresh stale entry for {src_mac}"
        elif previous is None:
            learned_note = f"learn {src_mac} on {in_port}"
        elif previous.get("port") != in_port:
            learned_note = f"move {src_mac}: {previous['port']} -> {in_port}"
        else:
            learned_note = f"refresh {src_mac} on {in_port}"

        # 2. destination decision
        decision = "flood"
        note = ""
        if dst_mac is None:
            out_ports = self._usable_out_ports(switch, in_port)
            sw.floods += 1
            record.flood_switches.append(switch)
            note = "broadcast: flood all other forwarding ports"
            for p in out_ports:
                item = f"{switch}:{p}"
                if item not in record.flood_ports:
                    record.flood_ports.append(item)
                link = _port_link(switch, p)
                if link and link not in record.flood_links:
                    record.flood_links.append(link)
        else:
            entry = sw.mac_table.get(dst_mac) or {}
            valid = entry.get("epoch") == self.epoch and entry.get("port")
            if not valid:
                out_ports = self._usable_out_ports(switch, in_port)
                sw.floods += 1
                record.flood_switches.append(switch)
                stale = entry.get("port")
                if stale:
                    stale_state = self.port_state(switch, stale)
                    record.stale_entries.append({
                        "switch": switch,
                        "mac": dst_mac,
                        "port": stale,
                        "port_state": stale_state,
                        "learned_epoch": entry.get("epoch"),
                        "current_epoch": self.epoch,
                    })
                    note = (
                        f"stale {dst_mac} -> {stale} (port still {stale_state}) "
                        f"from epoch {entry.get('epoch')} ignored "
                        f"(current epoch {self.epoch}); flood"
                    )
                else:
                    note = f"unknown {dst_mac}: flood"
                    decision = "flood-unknown"
                decision = "flood-stale" if stale else decision
                for p in out_ports:
                    item = f"{switch}:{p}"
                    if item not in record.flood_ports:
                        record.flood_ports.append(item)
                    link = _port_link(switch, p)
                    if link and link not in record.flood_links:
                        record.flood_links.append(link)
            elif entry["port"] == in_port:
                out_ports = []
                decision = "filter"
                note = f"{dst_mac} learned on ingress port {in_port}; filter"
            elif not self.port_usable(switch, entry["port"]):
                out_ports = self._usable_out_ports(switch, in_port)
                sw.floods += 1
                record.flood_switches.append(switch)
                note = (
                    f"known {dst_mac} -> {entry['port']} is not forwarding; "
                    "fallback flood"
                )
                decision = "flood-unusable"
                for p in out_ports:
                    item = f"{switch}:{p}"
                    if item not in record.flood_ports:
                        record.flood_ports.append(item)
                    link = _port_link(switch, p)
                    if link and link not in record.flood_links:
                        record.flood_links.append(link)
            else:
                out_ports = [entry["port"]]
                decision = "known"
                note = f"known {dst_mac} -> {entry['port']}"

        record.hops.append({
            "switch": switch,
            "in_port": in_port,
            "learned": learned_note,
            "decision": decision,
            "out_ports": list(out_ports),
            "note": note,
        })

        # 3. transmit
        for port in out_ports:
            link = _port_link(switch, port)
            if link is None or not self.is_link_up(link):
                continue
            sw.frames_out += 1
            other = _far_end(switch, port)
            record.hops.append({
                "switch": switch,
                "out_port": port,
                "link": link,
                "to": other,
            })
            if other is None:
                continue
            if other.startswith("S") and ":" in other:
                nxt_sw, nxt_port = other.split(":", 1)
                if self.port_state(nxt_sw, nxt_port) != FORWARDING:
                    continue
                if nxt_sw in visited:
                    record.loops_prevented += 1
                    continue
                child_route = {
                    "host": route["host"],
                    "links": route["links"] + [link],
                    "switches": list(route["switches"]),
                }
                self._switch(
                    record,
                    nxt_sw,
                    nxt_port,
                    src_mac,
                    dst_mac,
                    dst_name,
                    child_route,
                    visited,
                )
                continue

            # access link to a terminal
            target_host = self.hosts.get(other)
            if target_host is None:
                continue
            if dst_mac is not None and dst_mac != target_host.mac:
                continue
            delivered_route = {
                "host": target_host.name,
                "links": route["links"] + [link],
                "switches": list(route["switches"]),
            }
            record.routes.append(delivered_route)
            record.delivered_to.append(target_host.name)
            target_host.received.append(record.frame_id)
            if dst_name is not None and target_host.name == dst_name:
                record.target_routes.append(delivered_route["links"])
                record.target_receptions += 1

    def active_switch_edges(self) -> List[str]:
        """Inter-switch links whose both endpoint ports are FORWARDING."""
        edges = []
        for link, (a, b) in LINKS.items():
            if not self.is_link_up(link):
                continue
            endpoints_sw = []
            for ep in (a, b):
                if ep.startswith("S") and ":" in ep:
                    sw, port = ep.split(":", 1)
                    if not self.port_usable(sw, port):
                        break
                    endpoints_sw.append(sw)
                else:
                    endpoints_sw = []
                    break
            if len(endpoints_sw) == 2:
                edges.append(link)
        return edges

    def loop_audit(self) -> dict:
        """Check the forwarding graph seen by switches is a forest."""
        adj: Dict[str, List[str]] = {sw: [] for sw in SWITCHES}
        edge_list = []
        for link, (a, b) in LINKS.items():
            if a.startswith("T") or b.startswith("T"):
                continue
            if link not in self.active_switch_edges():
                continue
            sa = a.split(":", 1)[0]
            sb = b.split(":", 1)[0]
            adj[sa].append(sb)
            adj[sb].append(sa)
            edge_list.append(link)
        visited: Set[str] = set()
        parent: Dict[str, Optional[str]] = {}

        def dfs(node: str) -> bool:
            visited.add(node)
            for nxt in adj[node]:
                if nxt not in visited:
                    parent[nxt] = node
                    if dfs(nxt):
                        return True
                elif parent.get(node) != nxt:
                    return True
            return False

        for node in SWITCHES:
            parent[node] = None
        cycle = False
        for node in SWITCHES:
            if node not in visited:
                parent[node] = None
                if dfs(node):
                    cycle = True
        return {
            "loop_free": not cycle,
            "active_switch_edges": edge_list,
            "switches": list(SWITCHES),
            "note": "switching graph is a forest; no forwarding loop",
        }

    def reset(self) -> None:
        self.__init__()

    # ------------------------------------------------------------------
    # report
    # ------------------------------------------------------------------
    def state(self) -> dict:
        return {
            "mode": "standby" if self.standby_active else "main",
            "standby_active": self.standby_active,
            "main_links": dict(self.main_up),
            "blocked_ports": self._blocked_port_strings(),
            "learning_epoch": self.epoch,
            "active_components": self.active_components(),
            "loop_audit": self.loop_audit(),
            "switches": {
                name: {
                    "ports": [
                        {
                            "port": p,
                            "state": self.port_state(name, p),
                            "link": _port_link(name, p),
                        }
                        for p in sw.ports
                    ],
                    "mac_table": [
                        {
                            "mac": mac,
                            "port": entry["port"],
                            "epoch": entry["epoch"],
                            "valid": entry["epoch"] == self.epoch,
                        }
                        for mac, entry in sorted(sw.mac_table.items())
                    ],
                    "frames_in": sw.frames_in,
                    "frames_out": sw.frames_out,
                    "floods": sw.floods,
                }
                for name, sw in self.switches.items()
            },
            "hosts": {
                name: {
                    "mac": h.mac,
                    "switch": h.access_switch,
                    "port": h.access_port,
                    "received": list(h.received),
                }
                for name, h in self.hosts.items()
            },
            "frames_sent": self.frame_counter,
            "events": list(reversed(self.events[-30:])),
            "history": list(self.history[:30]),
        }


def _far_end(switch: str, port: str) -> Optional[str]:
    link = _port_link(switch, port)
    if link is None:
        return None
    mine = f"{switch}:{port}"
    for ep in LINKS[link]:
        if ep != mine:
            return ep
    return None

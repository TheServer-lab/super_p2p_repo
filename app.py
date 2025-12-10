# app.py  (replace your existing file with this)
import os
import time
import json
import threading
from flask import Flask, request, jsonify, abort

app = Flask(__name__)

PEER_FILE = os.environ.get("PEER_FILE", "peers.json")
PEER_TIMEOUT = int(os.environ.get("PEER_TIMEOUT", 120))  # seconds before a peer considered stale
PRUNE_INTERVAL = int(os.environ.get("PRUNE_INTERVAL", 30))  # seconds between prune runs

_peers_lock = threading.Lock()
_peers = {}  # peer_id -> { ip, port, name, meta(optional), last }

def load_peers():
    global _peers
    try:
        if os.path.exists(PEER_FILE):
            with open(PEER_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                # convert keys to str and ensure structure
                _peers = {str(k): v for k, v in data.items()}
                return True
    except Exception:
        pass
    _peers = {}
    return False

def save_peers():
    try:
        with _peers_lock:
            with open(PEER_FILE, "w", encoding="utf-8") as f:
                json.dump(_peers, f)
    except Exception:
        # don't crash server on disk failure
        pass

def prune_stale_peers():
    while True:
        now = time.time()
        removed = []
        with _peers_lock:
            stale = [pid for pid,info in _peers.items() if now - info.get("last", 0) > PEER_TIMEOUT]
            for pid in stale:
                removed.append(pid)
                del _peers[pid]
            if removed:
                save_peers()
        time.sleep(PRUNE_INTERVAL)

@app.route("/announce", methods=["POST"])
def announce():
    """
    Register or refresh a peer.
    JSON body: { "peer_id": str, "port": int, "name": str (opt), "meta": dict (opt) }
    The server records request.remote_addr as the peer IP.
    """
    data = request.get_json(force=True, silent=True)
    if not data or "peer_id" not in data or "port" not in data:
        return jsonify({"status":"error","msg":"missing peer_id or port"}), 400

    peer_id = str(data["peer_id"])
    port = int(data["port"])
    name = data.get("name", "")
    meta = data.get("meta", {})

    entry = {
        "ip": request.remote_addr,
        "port": port,
        "name": name,
        "meta": meta,
        "last": time.time()
    }

    with _peers_lock:
        _peers[peer_id] = entry
        save_peers()

    return jsonify({"status":"ok","peer_id": peer_id, "info": entry})

@app.route("/heartbeat", methods=["POST"])
def heartbeat():
    """
    Keep-alive ping to refresh last-seen timestamp.
    JSON body: { "peer_id": str }
    """
    data = request.get_json(force=True, silent=True)
    if not data or "peer_id" not in data:
        return jsonify({"status":"error","msg":"missing peer_id"}), 400

    peer_id = str(data["peer_id"])
    with _peers_lock:
        if peer_id in _peers:
            _peers[peer_id]["last"] = time.time()
            save_peers()
            return jsonify({"status":"ok","peer_id":peer_id})
        else:
            return jsonify({"status":"error","msg":"peer_id not found"}), 404

@app.route("/goodbye", methods=["POST"])
def goodbye():
    """
    Remove a peer from the registry on graceful shutdown.
    JSON body: { "peer_id": str }
    """
    data = request.get_json(force=True, silent=True)
    if not data or "peer_id" not in data:
        return jsonify({"status":"error","msg":"missing peer_id"}), 400

    peer_id = str(data["peer_id"])
    with _peers_lock:
        if peer_id in _peers:
            del _peers[peer_id]
            save_peers()
            return jsonify({"status":"ok","peer_id":peer_id})
        else:
            return jsonify({"status":"error","msg":"peer_id not found"}), 404

@app.route("/peers", methods=["GET"])
def get_peers():
    """
    Get list of peers.
    Query params:
      - freshness (seconds): only include peers seen within this many seconds. Default = PEER_TIMEOUT
      - limit (int): max peers to return
    """
    try:
        freshness = int(request.args.get("freshness", PEER_TIMEOUT))
    except Exception:
        freshness = PEER_TIMEOUT
    try:
        limit = int(request.args.get("limit", 0))
    except Exception:
        limit = 0

    now = time.time()
    with _peers_lock:
        filtered = {pid: info for pid,info in _peers.items() if now - info.get("last", 0) <= freshness}
        # sort by last desc
        sorted_items = sorted(filtered.items(), key=lambda kv: kv[1].get("last",0), reverse=True)
        if limit and limit > 0:
            sorted_items = sorted_items[:limit]
        result = {pid: info for pid, info in sorted_items}
    return jsonify(result)

@app.route("/peer/<peer_id>", methods=["GET"])
def get_peer(peer_id):
    with _peers_lock:
        info = _peers.get(peer_id)
        if not info:
            return jsonify({"status":"error","msg":"not found"}), 404
        return jsonify(info)

@app.route("/search", methods=["GET"])
def search_peers():
    """
    Search peers by partial name or IP.
    Query params:
      - name: substring to match in name (case-insensitive)
      - ip: substring to match in ip (partial)
    """
    name_q = request.args.get("name")
    ip_q = request.args.get("ip")
    with _peers_lock:
        items = []
        for pid, info in _peers.items():
            if name_q:
                if name_q.lower() in (info.get("name","").lower()):
                    items.append((pid, info))
                    continue
            if ip_q:
                if ip_q in info.get("ip",""):
                    items.append((pid, info))
                    continue
    result = {pid: info for pid, info in items}
    return jsonify(result)

@app.route("/stats", methods=["GET"])
def stats():
    now = time.time()
    with _peers_lock:
        total = len(_peers)
        active = sum(1 for info in _peers.values() if now - info.get("last",0) <= PEER_TIMEOUT)
    return jsonify({"total": total, "active": active, "peer_timeout": PEER_TIMEOUT})

@app.route("/", methods=["GET"])
def index():
    return jsonify({"status":"Super P2P Bootstrap Running", "peers": len(_peers)})

if __name__ == "__main__":
    # load on startup
    load_peers()
    # start prune thread
    t = threading.Thread(target=prune_stale_peers, daemon=True)
    t.start()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)

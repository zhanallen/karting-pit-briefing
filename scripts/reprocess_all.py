import urllib.request
import json

def main():
    res = urllib.request.urlopen("http://localhost:8090/api/v1/sessions")
    sessions = json.loads(res.read())
    print(f"Total sessions to reprocess: {len(sessions)}")
    for s in sessions:
        sid = s["session_id"]
        try:
            req = urllib.request.Request(f"http://localhost:8090/api/v1/sessions/{sid}/reprocess", method="POST")
            r = urllib.request.urlopen(req)
            data = json.loads(r.read())
            print(f"[{sid}] -> track_name: '{data['track_name']}', track_id: {data.get('track_id')}, laps: {data['total_laps']}")
        except Exception as e:
            print(f"[{sid}] -> Error: {e}")

if __name__ == "__main__":
    main()

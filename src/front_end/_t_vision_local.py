import base64, json, time, urllib.request, pathlib

img = pathlib.Path(r"C:\Users\zjx\AppData\Local\Temp\live_frame.png")
b64 = base64.b64encode(img.read_bytes()).decode()
body = {"image_base64": b64}
req = urllib.request.Request("http://127.0.0.1:6191/api/vision",
                             data=json.dumps(body).encode(),
                             headers={"Content-Type": "application/json"}, method="POST")
for i in range(2):
    t = time.time()
    with urllib.request.urlopen(req, timeout=120) as r:
        out = json.loads(r.read().decode())
    print(f"{time.time()-t:.1f}s model={out.get('model')} via={out.get('via')} "
          f"expr={out.get('expr')} reply={str(out.get('reply'))[:200]}")

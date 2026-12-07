"""Objects lying on the three colour mats, by FIXED mat rectangles (the mats are taped; colour-based zone finding broke
when the tray got its black mat). The mat tells the type, as in the game: red = bottle cap, purple = fishing net, green = foam.
An object = a blob whose colour differs from the mat's own median colour.
  zone_objs.py            -> prints one JSON line {"cap": [[u,v],...], "net": [...], "foam": [...]} in 1920x1080 gantry pixels
  zone_objs.py --draw     -> also saves /tmp/zone_objs.jpg
Rectangles are in the 1280x720 picture; edit ZONES if a mat is moved."""
import json, sys, urllib.request
import cv2, numpy as np
ZONES = {"cap": (146, 180, 262, 495), "net": (276, 168, 432, 482), "foam": (688, 128, 962, 444)}   # x0, y0, x1, y1


def find(im):
    lab = cv2.cvtColor(cv2.GaussianBlur(im, (5, 5), 0), cv2.COLOR_BGR2LAB).astype(np.float32); out = {}
    for k, (x0, y0, x1, y1) in ZONES.items():
        z = lab[y0:y1, x0:x1]; med = np.median(z.reshape(-1, 3), axis=0); d = np.linalg.norm(z - med, axis=2)
        m = ((d > 13) & (z[..., 0] > med[0] - 6)).astype(np.uint8) * 255      # differs from the mat and is not a shadow; m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)); m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
        n, _, st, cen = cv2.connectedComponentsWithStats(m); out[k] = []
        for i in range(1, n):
            if 500 < st[i, 4] < 9000 and min(st[i, 2], st[i, 3]) > 18:
                out[k].append([round((cen[i][0] + x0) * 1.5), round((cen[i][1] + y0) * 1.5)])
    return out


if __name__ == "__main__":
    im = cv2.resize(cv2.imdecode(np.frombuffer(urllib.request.urlopen("http://127.0.0.1:8090/snapshot/top.jpg", timeout=5).read(), np.uint8), 1), (1280, 720)); o = find(im); print(json.dumps(o))
    if "--draw" in sys.argv:
        for k, (x0, y0, x1, y1) in ZONES.items():
            cv2.rectangle(im, (x0, y0), (x1, y1), (0, 255, 255), 2); cv2.putText(im, k, (x0, y0 - 6), 0, 0.6, (0, 255, 255), 2)
            for u, v in o[k]: cv2.circle(im, (int(u / 1.5), int(v / 1.5)), 14, (0, 255, 0), 3)
        cv2.imwrite("/tmp/zone_objs.jpg", im)

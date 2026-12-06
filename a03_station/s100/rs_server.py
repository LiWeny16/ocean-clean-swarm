"""RealSense colour + aligned depth server for the Moonfall table (replaces the debug page on :8099).
GET /raw.jpg /snapshot.jpg /stream (mjpeg)  /depth.png (16-bit mm, aligned to colour)  /depth_vis.jpg  /intrinsics.json  /api/status"""
import json, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import numpy as np, cv2, pyrealsense2 as rs
W, H, FPS = 640, 480, 15
L = threading.Lock(); S = {'color': None, 'depth': None, 't': 0.0, 'n': 0, 'intr': None, 'err': None}
def cam():
    while True:
        try:
            pipe = rs.pipeline(); cfg = rs.config()
            cfg.enable_stream(rs.stream.depth, W, H, rs.format.z16, FPS); cfg.enable_stream(rs.stream.color, W, H, rs.format.bgr8, FPS)
            prof = pipe.start(cfg); al = rs.align(rs.stream.color)
            i = prof.get_stream(rs.stream.color).as_video_stream_profile().get_intrinsics()
            sc = prof.get_device().first_depth_sensor().get_depth_scale()
            S['intr'] = {'w': i.width, 'h': i.height, 'fx': i.fx, 'fy': i.fy, 'cx': i.ppx, 'cy': i.ppy, 'dist': list(i.coeffs), 'depth_scale_m': sc, 'usb': prof.get_device().get_info(rs.camera_info.usb_type_descriptor)}
            S['err'] = None
            while True:
                f = al.process(pipe.wait_for_frames(5000)); c, d = f.get_color_frame(), f.get_depth_frame()
                if not c or not d: continue
                dm = (np.asanyarray(d.get_data()).astype(np.float32) * sc * 1000).astype(np.uint16)
                with L: S['color'] = np.asanyarray(c.get_data()).copy(); S['depth'] = dm; S['t'] = time.time(); S['n'] += 1
        except Exception as e:
            S['err'] = repr(e); time.sleep(2)
            try: pipe.stop()
            except Exception: pass
class Hd(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, b, ct, code=200):
        self.send_response(code); self.send_header('Content-Type', ct); self.send_header('Content-Length', str(len(b)))
        self.send_header('Access-Control-Allow-Origin', '*'); self.send_header('Cache-Control', 'no-store'); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        p = self.path.split('?')[0]
        with L: c, d, t = S['color'], S['depth'], S['t']
        if p == '/api/status': return self.out(json.dumps({'ok': c is not None and time.time() - t < 2, 'age': round(time.time() - t, 2), 'frames': S['n'], 'err': S['err'], 'intr': S['intr']}).encode(), 'application/json')
        if p == '/intrinsics.json': return self.out(json.dumps(S['intr']).encode(), 'application/json')
        if c is None: return self.out(b'no frame', 'text/plain', 503)
        if p in ('/raw.jpg', '/snapshot.jpg', '/'): return self.out(cv2.imencode('.jpg', c, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes(), 'image/jpeg')
        if p == '/depth.png': return self.out(cv2.imencode('.png', d)[1].tobytes(), 'image/png')
        if p == '/depth_vis.jpg': return self.out(cv2.imencode('.jpg', cv2.applyColorMap(cv2.convertScaleAbs(d, alpha=255.0 / 2000), cv2.COLORMAP_JET))[1].tobytes(), 'image/jpeg')
        if p == '/stream':
            self.send_response(200); self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=f'); self.end_headers()
            try:
                while True:
                    with L: c = S['color']
                    b = cv2.imencode('.jpg', c, [cv2.IMWRITE_JPEG_QUALITY, 75])[1].tobytes()
                    self.wfile.write(b'--f\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n' % len(b) + b + b'\r\n'); time.sleep(0.1)
            except Exception: return
        self.out(b'not found', 'text/plain', 404)
threading.Thread(target=cam, daemon=True).start()
ThreadingHTTPServer(('0.0.0.0', 8099), Hd).serve_forever()

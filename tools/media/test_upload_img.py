import urllib.request, uuid, sys

path = sys.argv[1]
endpoint = sys.argv[2] if len(sys.argv) > 2 else "upload_image"
boundary = "----jc" + uuid.uuid4().hex[:8]
data = open(path, "rb").read()
import os
fname = "up" + os.path.splitext(path)[1]
head = (f"--{boundary}\r\n"
        f"Content-Disposition: form-data; name=\"file\"; filename=\"{fname}\"\r\n"
        f"Content-Type: application/octet-stream\r\n\r\n").encode()
tail = f"\r\n--{boundary}--\r\n".encode()
body = head + data + tail
req = urllib.request.Request(
    f"http://127.0.0.1:8765/api/media/{endpoint}",
    data=body,
    headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
print(urllib.request.urlopen(req, timeout=120).read().decode())

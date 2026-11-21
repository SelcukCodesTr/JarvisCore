import urllib.request, uuid, sys

path = sys.argv[1] if len(sys.argv) > 1 else r"E:\JarvisCoreModels\audio\out\test_tts.wav"
boundary = "----jc" + uuid.uuid4().hex[:8]
data = open(path, "rb").read()
head = (f"--{boundary}\r\n"
        f"Content-Disposition: form-data; name=\"file\"; filename=\"up.wav\"\r\n"
        f"Content-Type: audio/wav\r\n\r\n").encode()
tail = f"\r\n--{boundary}--\r\n".encode()
body = head + data + tail
req = urllib.request.Request(
    "http://127.0.0.1:8765/api/media/transcribe_upload?language=tr",
    data=body,
    headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
print(urllib.request.urlopen(req, timeout=600).read().decode())

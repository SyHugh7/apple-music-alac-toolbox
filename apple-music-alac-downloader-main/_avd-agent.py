import frida, time, traceback

PKG   = "com.apple.android.music"
AGENT = r"D:\Music\apple-music-alac-downloader-main\agent.js"
LOG   = r"D:\Music\_avd-agent.log"

def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass

def main():
    open(LOG, "w", encoding="utf-8").close()
    log("=== runner start ===")
    dev = frida.get_remote_device()
    log("access=" + str(dev.query_system_parameters().get("access")))
    pid = dev.spawn([PKG])
    log("spawned pid=" + str(pid))
    sess = dev.attach(pid)
    script = sess.create_script(open(AGENT, encoding="utf-8").read())
    script.on("message", lambda m, d: log("msg:" + str(m)))
    sess.on("detached", lambda r, c: log("DETACHED:" + str(r)))
    script.load()
    log("agent loaded OK")
    dev.resume(pid)
    log("resumed; holding session")
    while True:
        time.sleep(30)

try:
    main()
except Exception as e:
    log("ERROR: " + repr(e))
    log(traceback.format_exc())
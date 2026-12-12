"""Local service; run from the project root with Python 3.11."""
import argparse
import os
import secrets


def main():
    parser = argparse.ArgumentParser()
    # EDGEAI_HOST/PORT are what containers and PaaS platforms set; the loopback
    # default is what keeps a laptop from being reachable by the whole network
    # just because someone ran the service.
    parser.add_argument("--host", default=os.environ.get("EDGEAI_HOST", "127.0.0.1"))
    parser.add_argument("--port", default=int(os.environ.get("PORT", "8000")), type=int)
    parser.add_argument("--cert")
    parser.add_argument("--key")
    args = parser.parse_args()
    generated = "EDGEAI_TOKEN" not in os.environ
    os.environ.setdefault("EDGEAI_TOKEN", secrets.token_urlsafe(24))
    print("\nPAIRING TOKEN (trusted devices only): " + os.environ["EDGEAI_TOKEN"], flush=True)
    if generated and args.host not in ("127.0.0.1", "localhost", "::1"):
        # A token that only exists in this process's memory is safe but useless
        # across restarts: every visitor is signed out by a redeploy.
        print("NOTE: EDGEAI_TOKEN is not set, so this token is random and will change "
              "on restart. Set it in the environment for a hosted deployment.", flush=True)
    print("Camera images stay on this machine; initial model download requires internet.", flush=True)
    print("Phone browser camera requires trusted HTTPS. IP Webcam/MJPEG is the simpler LAN fallback.\n", flush=True)
    from edgeai.server import create_app
    import uvicorn
    uvicorn.run(create_app(), host=args.host, port=args.port,
                ssl_certfile=args.cert, ssl_keyfile=args.key, access_log=False)

if __name__ == "__main__":
    main()

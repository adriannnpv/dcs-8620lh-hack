#!/usr/bin/env python3
"""RTSP proxy that fixes Content-Length and Content-Base for DCS-8620LH camera."""
import socket
import select
import threading
import time

CAMERA_IP = "10.0.0.200"
CAMERA_PORT = 554
LISTEN_PORT = 8554


def fix_response(data):
    """Fix empty Content-Length and wrong Content-Base in RTSP responses."""
    data = data.replace(b'rtsp://127.0.0.1/', f'rtsp://{CAMERA_IP}/'.encode())

    marker = b'Content-Length: \r\n'
    if marker not in data:
        return data

    parts = data.split(b'\r\n\r\n', 1)
    if len(parts) != 2:
        return data

    body = parts[1]
    cl = len(body)
    fixed = data.replace(marker, f'Content-Length: {cl}\r\n'.encode(), 1)
    print(f"  [FIX] Content-Length set to {cl}")
    return fixed


def handle_client(client_sock, addr):
    print(f"[+] Client {addr}")
    try:
        camera = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        camera.settimeout(5)
        camera.connect((CAMERA_IP, CAMERA_PORT))
        camera.settimeout(None)
    except Exception as e:
        print(f"[-] Can't connect to camera: {e}")
        client_sock.close()
        return

    cam_buffer = b''
    buffering = False

    sockets = [client_sock, camera]
    try:
        while True:
            # Short timeout when buffering to collect full response
            timeout = 0.3 if buffering else 300
            readable, _, _ = select.select(sockets, [], [], timeout)

            if not readable:
                if buffering:
                    # Timeout while buffering - flush what we have
                    fixed = fix_response(cam_buffer)
                    client_sock.sendall(fixed)
                    cam_buffer = b''
                    buffering = False
                    continue
                print(f"  [TIMEOUT]")
                break

            for sock in readable:
                data = sock.recv(65536)
                if not data:
                    if buffering and cam_buffer:
                        client_sock.sendall(fix_response(cam_buffer))
                    return

                if sock is client_sock:
                    first_line = data.split(b'\r\n')[0].decode(errors='replace')
                    print(f"  C->S: {first_line}")
                    camera.sendall(data)
                else:
                    # Camera -> Client
                    if buffering:
                        cam_buffer += data
                        # Check if we have complete response now
                        if b'\r\n\r\n' in cam_buffer:
                            parts = cam_buffer.split(b'\r\n\r\n', 1)
                            if len(parts[1]) > 0:
                                # Have body, flush
                                fixed = fix_response(cam_buffer)
                                client_sock.sendall(fixed)
                                cam_buffer = b''
                                buffering = False
                    elif b'Content-Length: \r\n' in data:
                        # Start buffering to collect body
                        cam_buffer = data
                        parts = data.split(b'\r\n\r\n', 1)
                        if len(parts) == 2 and len(parts[1]) > 0:
                            # Body already arrived in same packet
                            fixed = fix_response(data)
                            client_sock.sendall(fixed)
                            cam_buffer = b''
                        else:
                            buffering = True
                            print(f"  [BUF] Buffering response to collect body...")
                    else:
                        # Normal passthrough (SETUP/PLAY responses, RTP data)
                        if data[:4] != b'$\x00' and data[:1] != b'$':
                            first_line = data.split(b'\r\n')[0].decode(errors='replace')
                            print(f"  S->C: {first_line[:120]}")
                        client_sock.sendall(data)
    except (BrokenPipeError, ConnectionResetError) as e:
        print(f"  [CONN] {e}")
    except Exception as e:
        print(f"  [ERR] {type(e).__name__}: {e}")
    finally:
        client_sock.close()
        camera.close()
        print(f"[-] Client {addr} disconnected")


def main():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("0.0.0.0", LISTEN_PORT))
    server.listen(5)
    print(f"RTSP proxy on :{LISTEN_PORT} -> {CAMERA_IP}:{CAMERA_PORT}")
    print(f"Connect: ffplay -rtsp_transport tcp rtsp://localhost:{LISTEN_PORT}/live/profile.1")

    while True:
        client, addr = server.accept()
        threading.Thread(target=handle_client, args=(client, addr), daemon=True).start()


if __name__ == "__main__":
    main()

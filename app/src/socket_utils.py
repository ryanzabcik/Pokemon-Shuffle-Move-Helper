import socket
from pathlib import Path
from typing import Optional
from src import custom_utils, metal_tracker
from src import log_utils

log = log_utils.get_logger()

socket_port = None #type: ignore
PREFERENCES_PATH = Path.joinpath(Path.home(), "Shuffle-Move", "config", "preferences.txt")
custom_utils.verify_shuffle_file(PREFERENCES_PATH)

def load_socket_port():
    global socket_port
    try:
        lines = custom_utils.read_text_lines(PREFERENCES_PATH)
        
        for line in lines:
            if "SOCKET_PORT" in line:
                socket_port = int(line.split()[-1])
                return
    except:
        pass
    log.error(f"No SOCKET_PORT found in {PREFERENCES_PATH.as_posix()}")
    socket_port = 54321
    return


def send_command(command: str, timeout: int = 50, log_result: bool = True) -> str:
    global socket_port
    try:
        if not socket_port:
            load_socket_port()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(('localhost', socket_port))  # Use the same port as in the Java application
            message = f"{command}\n".encode('utf-8')
            s.sendall(message)
            result = s.recv(10000).decode('utf-8')
            if not result:
                log.error(f"Socket connected on port {socket_port} but without any response.")
            else:
                result = result.strip()
                if log_result:
                    log.info(f"Shuffle Move Result: {result}")
            return result
    except:
        log.error(f"Cant connect to the socket on port {socket_port}, check if Shuffle Move is opened or if the port is being used by another program")
        return ""


def loadNewBoard(method="loadNewBoard"):
    return send_command(method, timeout=50, log_result=True)


def get_board() -> Optional[list[str]]:
    resp = send_command("getBoard", timeout=10, log_result=False)
    return metal_tracker.parse_board_response(resp)


def apply_move(move_coords: str) -> Optional[list[str]]:
    resp = send_command(f"applyMove {move_coords}", timeout=10, log_result=False)
    return metal_tracker.parse_board_response(resp)

def ping_shuffle_move():
    # Connect to the Java application
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(5)
        s.connect(('localhost', socket_port))  # Use the same port as in the Java application
        s.sendall(b'ping\n')

        result = s.recv(1024).decode('utf-8')
        log.info(result)
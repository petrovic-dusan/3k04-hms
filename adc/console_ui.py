import getpass
import queue
import threading

from adc import messages

HELP = """Commands:
  login <user id>          log in (the secret is asked next and is not shown)
  drug <name>              choose a drug to dispense          (nurse)
  qty <number>             quantity to dispense               (nurse)
  refill unlock|extend <drawer> | refill list | refill finish      (pharmacist)
  repair faults | clear <id> | lock|unlock|extend <drawer> | calibrate <drawer> <count>
         | reboot | log [page] | finish                            (repair technician)
  logout                   end the session
  quit                     stop this ADC
Simulator commands start with 'sim' (type 'sim help')."""

COMMANDS = ("login", "drug", "qty", "logout", "refill", "repair")


class ConsoleUI:
    # the screen and the keyboard: typed lines become (command, args), message keys become text
    def __init__(self, out=print):
        self.out = out
        self.lines = queue.Queue()
        self.session_open = False
        self.notice = None            # a banner shown with every message (communication lost)

    # INPUT -------------------------------
    def start(self):
        threading.Thread(target=self.read_keyboard, daemon=True).start()

    def read_keyboard(self):
        # the only place that waits on a person typing, so the ADC keeps running meanwhile
        while True:
            try:
                line = input()
            except EOFError:
                self.lines.put(None)
                return
            words = line.split()
            if len(words) == 2 and words[0].lower() == "login":
                line += " " + getpass.getpass("Secret: ")
            self.lines.put(line)

    def next_line(self):
        # "" when nothing was typed, None when the input has ended
        try:
            return self.lines.get_nowait()
        except queue.Empty:
            return ""

    def parse(self, line):
        words = line.split()
        command, args = words[0].lower(), words[1:]
        if command == "help":
            self.out(HELP)
        elif command not in COMMANDS or (command == "login" and len(args) != 2):
            self.out("Unknown command. Type 'help' for the list of commands.")
        else:
            if command == "login":
                self.out(f"User ID: {args[0]}   Secret: {'*' * max(len(args[1]), 8)}")
            return command, args
        return None

    # OUTPUT -------------------------------
    def show(self, key, tag=None, private=False, **params):
        # private messages (drug names, menus) are never shown with nobody logged in
        if private and not self.session_open:
            return
        banner = f"{messages.text(self.notice)}\n" if self.notice else ""
        self.out(f"\n{banner}{f'[{tag}] ' if tag else ''}{messages.text(key, **params)}")

    def alert(self, title, key, **params):
        # text and a sound, never colour alone
        text = messages.text(key, **params)
        self.out(f"\n!! ALERT: {title} !!  {text}  (audible alert sounding)")

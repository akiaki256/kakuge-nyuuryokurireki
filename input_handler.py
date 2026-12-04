import time

# direction_stateから表示する方向を決定する16パターンテーブル
DIRECTION_TABLE = {
    (False, False, False, False): "N",
    (True,  False, False, False): "↑",
    (False, True,  False, False): "↓",
    (False, False, True,  False): "←",
    (False, False, False, True):  "→",
    (True,  False, True,  False): "↖",
    (True,  False, False, True):  "↗",
    (False, True,  True,  False): "↙",
    (False, True,  False, True):  "↘",
    (True,  True,  False, False): "N",   # 上下同時
    (False, False, True,  True):  "N",   # 左右同時
    (True,  True,  True,  False): "←",  # 上下相殺、左残る
    (True,  True,  False, True):  "→",  # 上下相殺、右残る
    (True,  False, True,  True):  "↑",  # 左右相殺、上残る
    (False, True,  True,  True):  "↓",  # 左右相殺、下残る
    (True,  True,  True,  True):  "N",   # 全相殺
}


class InputHandler:
    def __init__(self, config, settings):
        self.config = config
        self.debounce_threshold = settings["debounce_ms"] / 1000.0
        self.unstable_threshold = settings["unstable_ms"] / 1000.0

        self.direction_state = {"up": False, "down": False, "left": False, "right": False}
        self.button_state = {}

        for key in config.get("buttons", {}):
            self.button_state[key] = False

        # HAT状態を保持（HATはx,yが別々に来るため）
        self.hat_state = {"ABS_HAT0X": 0, "ABS_HAT0Y": 0}

        # 確定済みの状態
        self.confirmed_direction = "N"
        self.confirmed_buttons = set()

        # デバウンス用
        self.last_change_time = None
        self.pending = False

    def _update_direction_from_hat(self):
        """現在のHAT状態から全方向を一括更新"""
        hx = self.hat_state["ABS_HAT0X"]
        hy = self.hat_state["ABS_HAT0Y"]

        dir_config = self.config.get("directions", {})
        for dir_name, mapping in dir_config.items():
            if mapping["type"] == "hat":
                reg_code = mapping["code"]
                reg_value = mapping["value"]
                if reg_code == "ABS_HAT0X":
                    self.direction_state[dir_name] = (hx == reg_value and reg_value != 0)
                elif reg_code == "ABS_HAT0Y":
                    self.direction_state[dir_name] = (hy == reg_value and reg_value != 0)

    def process_event(self, event):
        """inputsライブラリのイベントを処理し、状態を更新"""
        if event.ev_type == "Sync":
            return

        state_changed = False

        # --- 方向入力判定 ---
        for dir_name, mapping in self.config.get("directions", {}).items():
            if mapping["type"] == "button":
                if event.ev_type == "Key" and event.code == mapping["code"]:
                    is_on = event.state == 1
                    if self.direction_state[dir_name] != is_on:
                        self.direction_state[dir_name] = is_on
                        state_changed = True

            elif mapping["type"] == "hat":
                if event.ev_type == "Absolute" and event.code in ("ABS_HAT0X", "ABS_HAT0Y"):
                    self.hat_state[event.code] = event.state
                    old_state = dict(self.direction_state)
                    self._update_direction_from_hat()
                    if self.direction_state != old_state:
                        state_changed = True

            elif mapping["type"] == "axis":
                if event.ev_type == "Absolute" and event.code == mapping["code"]:
                    threshold = 128
                    if mapping["direction"] == "negative":
                        is_on = event.state < -threshold
                    else:
                        is_on = event.state > threshold
                    if self.direction_state[dir_name] != is_on:
                        self.direction_state[dir_name] = is_on
                        state_changed = True

        # --- ボタン入力判定 ---
        for btn_key, btn_data in self.config.get("buttons", {}).items():
            mapping = btn_data.get("input")
            if mapping is None:
                continue

            if mapping["type"] == "button":
                if event.ev_type == "Key" and event.code == mapping["code"]:
                    is_on = event.state == 1
                    if self.button_state[btn_key] != is_on:
                        self.button_state[btn_key] = is_on
                        state_changed = True

            elif mapping["type"] == "axis":
                if event.ev_type == "Absolute" and event.code == mapping["code"]:
                    threshold = 128
                    if mapping["direction"] == "positive":
                        is_on = event.state > threshold
                    else:
                        is_on = event.state < -threshold
                    if self.button_state[btn_key] != is_on:
                        self.button_state[btn_key] = is_on
                        state_changed = True

        if state_changed:
            if not self.pending:
                self.last_change_time = time.perf_counter()
                self.pending = True

    def get_current_direction(self):
        state_tuple = (
            self.direction_state["up"],
            self.direction_state["down"],
            self.direction_state["left"],
            self.direction_state["right"],
        )
        return DIRECTION_TABLE[state_tuple]

    def get_active_buttons(self):
        active_raw = set()
        for btn_key, is_pressed in self.button_state.items():
            if is_pressed:
                active_raw.add(btn_key)

        active_decomposed = set()
        for btn_key in active_raw:
            btn_data = self.config.get("buttons", {}).get(btn_key)
            if btn_data is None:
                continue
            if "decompose" in btn_data:
                for individual in btn_data["decompose"]:
                    active_decomposed.add(individual)
            else:
                active_decomposed.add(btn_key)

        return active_decomposed

    def check_debounce(self):
        """閾値経過して状態が確定したら履歴エントリを返す"""
        if not self.pending:
            return None

        now = time.perf_counter()
        if now - self.last_change_time < self.debounce_threshold:
            return None

        self.pending = False

        current_direction = self.get_current_direction()
        current_buttons = self.get_active_buttons()

        if current_direction == self.confirmed_direction and current_buttons == self.confirmed_buttons:
            return None

        self.confirmed_direction = current_direction
        self.confirmed_buttons = current_buttons.copy()

        button_order = ["LP", "MP", "HP", "LK", "MK", "HK"]
        return {
            "direction": current_direction,
            "buttons": sorted(
                current_buttons,
                key=lambda x: button_order.index(x) if x in button_order else 99
            ) if current_buttons else [],
            "timestamp": now,
            "unstable": False,
        }

    def mark_unstable(self, history):
        """前のエントリの持続時間が短ければ不安定マークを付ける"""
        if len(history) < 2:
            return

        prev_entry = history[-2]
        current_entry = history[-1]

        duration = current_entry["timestamp"] - prev_entry["timestamp"]
        if duration < self.unstable_threshold:
            prev_entry["unstable"] = True

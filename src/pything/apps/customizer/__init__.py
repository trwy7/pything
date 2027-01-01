from pything.app import App
from pything.client_websocket import socket
from pything.settings import IntegerSetting

app = App(
    [
        IntegerSetting("hue", "Default hue", 151, min_value=0, max_value=360, unit="°"),
        IntegerSetting(
            "bgrotation",
            "Background rotation",
            350,
            min_value=0,
            max_value=360,
            unit="°",
        ),
        IntegerSetting(
            "backgroundlighttop",
            "Background top lightness",
            40,
            min_value=0,
            max_value=100,
            unit="%",
        ),
        IntegerSetting(
            "backgroundsattop",
            "Background top saturation",
            30,
            min_value=0,
            max_value=100,
            unit="%",
        ),
        IntegerSetting(
            "backgroundlightbottom",
            "Background bottom lightness",
            20,
            min_value=0,
            max_value=100,
            unit="%",
        ),
        IntegerSetting(
            "backgroundsatbottom",
            "Background bottom saturation",
            25,
            min_value=0,
            max_value=100,
            unit="%",
        ),
        IntegerSetting(
            "fontrounding",
            "Default font rounding",
            50,
            min_value=0,
            max_value=100,
            unit="%",
        ),
    ],
)

temp_accent = app.settings["hue"].get_value()
temp_bgrotation = app.settings["bgrotation"].get_value()
temp_background_light_top = app.settings["backgroundlighttop"].get_value()
temp_background_sat_top = app.settings["backgroundsattop"].get_value()
temp_background_light_bottom = app.settings["backgroundlightbottom"].get_value()
temp_background_sat_bottom = app.settings["backgroundsatbottom"].get_value()
temp_font_rounding = app.settings["fontrounding"].get_value()

@app.on_setting_update
@app.on_setting_modify
def send_accent(changed: dict[str, object]):
    global \
        temp_accent, \
        temp_background_light_top, \
        temp_background_sat_top, \
        temp_background_light_bottom, \
        temp_background_sat_bottom, \
        temp_font_rounding, \
        temp_bgrotation
    app.logger.debug("Customizer settings changed: %s", changed)
    if "hue" in changed:
        temp_accent = changed["hue"]
    if "bgrotation" in changed:
        temp_bgrotation = changed["bgrotation"]
    if "backgroundlighttop" in changed:
        temp_background_light_top = changed["backgroundlighttop"]
    if "backgroundsattop" in changed:
        temp_background_sat_top = changed["backgroundsattop"]
    if "backgroundlightbottom" in changed:
        temp_background_light_bottom = changed["backgroundlightbottom"]
    if "backgroundsatbottom" in changed:
        temp_background_sat_bottom = changed["backgroundsatbottom"]
    if "fontrounding" in changed:
        temp_font_rounding = changed["fontrounding"]
    send = [
        temp_accent,
        temp_bgrotation,
        temp_background_light_top,
        temp_background_sat_top,
        temp_background_light_bottom,
        temp_background_sat_bottom,
        temp_font_rounding,
    ]
    socket.emit("customizer", send)
    app.broadcast(
        "customizer",
        send,
    )
    app.logger.debug("Sent customizer settings: %s", send)


@socket.on("customizer+get")
def rs_accent(_=None):
    app.logger.debug("Client requested customizer settings")
    send_accent({})


@app.on_broadcast("set_accent")
def set_accent(hue):
    app.logger.debug("Received broadcast to set accent hue to %s", hue)
    send_accent({"hue": hue if hue is not None else app.settings["hue"].get_value()})


@app.on_startup
def on_startup():
    send_accent({})

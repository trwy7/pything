import webbrowser

from pything.app import App
from pything.settings import BooleanSetting, StringSetting
from pything.state import apps, PORT
from pything.web import redirect, render_template

app = App([BooleanSetting("warn", "Show settings hint (turn me off)", True), StringSetting("order", "App order (comma-seperated ids)", "")])


@app.on_setting_update
def hidewarn(changed: dict[str, object]):
    if "warn" in changed:
        app.settings["warn"].hidden = not changed["warn"]


hidewarn({"warn": app.settings["warn"].get_value()})


@app.blueprint.route("/launch")
def launch():
    order = [app_id.strip() for app_id in app.settings["order"].get_value().split(",") if app_id.strip()]
    ordered_apps = {app_id: apps[app_id] for app_id in order if app_id in apps}
    ordered_apps.update((app_id, dashboard_app) for app_id, dashboard_app in apps.items() if app_id not in ordered_apps)
    return render_template(f"{app.dirname}/pages/index.html", apps=ordered_apps)


@app.blueprint.route("/settings")
def opensettings():
    webbrowser.open_new(f"http://127.0.0.1:{PORT}/settings")
    return redirect("/apps/dashboard/launch")

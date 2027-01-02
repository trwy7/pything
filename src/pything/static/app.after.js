const autoTime = document.getElementById("auto-time")
if (autoTime) {
    console.log("Found auto-time element")
    setInterval(() => {
        updateAutoTime(autoTime)
    }, 1000);
}
// Signal to the client that we are ready
if (!skip_auto_app_load) {
    window.addEventListener("load", () => {
        if (document.fonts && document.fonts.ready) {
            document.fonts.ready.then(() => {
                sendToClient("loaded", 1);
            });
        } else {
            sendToClient("loaded", 1);
        }
    });
}
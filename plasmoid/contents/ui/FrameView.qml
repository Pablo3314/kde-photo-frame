// Marco de Fotos · vista compartida por el widget de Plasma y la ventana a pantalla completa.
// Solo usa QtQuick, QtQuick.Effects y XMLHttpRequest contra el servicio local
// para funcionar igual en Plasma 6 y en la ventana PySide6 independiente.
import QtQuick
import QtQuick.Effects

FocusScope {
    id: root

    // ------------------------------------------------------------- propiedades
    property string backendUrl: "http://127.0.0.1:8765"
    property bool active: true
    property bool hostWindow: false          // true: ventana grande/pantalla completa (muestra hora al pasar el ratón)
    property color accentColor: sysPal.highlight
    property var appearance: ({
        "slide_interval": 20, "transition": "kenburns", "fit_mode": "auto",
        "show_clock": true, "show_date": true, "show_weather": true,
        "show_photo_info": true, "use_24h": true, "clock_corner": "topRight",
        "shuffle": true, "dim": 0.35
    })
    property var photos: []
    property var currentPhoto: null
    property var pendingPhoto: null
    property int currentIndex: -1
    property int pendingIndex: -1
    property int pendingDirection: 1
    property bool pendingInstant: false
    property bool loadingPhoto: false
    property int activeLayer: 0
    property int failureCount: 0
    property int revision: 0
    property var weatherInfo: null
    property string viewState: "loading"      // loading | ready | empty | error
    property string errorMessage: ""
    property bool backendUnreachable: false
    property bool paused: false
    property int imageWidth: 1600
    property date now: new Date()
    property bool controlsShown: false
    property string noticeText: ""
    property real slideProgress: 0.0

    signal fullscreenToggleRequested()
    signal quitRequested()

    SystemPalette {
        id: sysPal
        colorGroup: SystemPalette.Active
    }

    // ------------------------------------------------------- paleta de acento
    readonly property color accentHover: Qt.lighter(root.accentColor, 1.22)
    readonly property color accentPressed: Qt.darker(root.accentColor, 1.12)
    readonly property color accentBorder: Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.55)
    readonly property color accentSoft: Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.24)
    readonly property color accentText: (0.299 * root.accentColor.r + 0.587 * root.accentColor.g + 0.114 * root.accentColor.b) > 0.62 ? "#111318" : "#ffffff"

    // ------------------------------------------------------------- tamaños
    readonly property real minDim: Math.min(width, height)
    readonly property bool compact: width < 440 || height < 280
    readonly property real frameRadius: root.hostWindow ? 0 : Math.max(14, Math.min(26, Math.round(root.minDim * 0.05)))
    readonly property real clockSize: Math.max(24, Math.min(82, Math.min(width * 0.068, height * 0.15)))
    readonly property real dateSize: Math.max(12, Math.round(clockSize * 0.28))
    readonly property real weatherSize: Math.max(12, Math.round(clockSize * 0.26))
    readonly property real infoSize: Math.max(10, Math.min(14, Math.round(minDim * 0.022)))
    readonly property real buttonSize: compact ? Math.max(28, Math.min(34, Math.round(minDim * 0.13))) : Math.max(36, Math.min(44, Math.round(minDim * 0.048)))
    readonly property real playButtonSize: compact ? Math.round(buttonSize * 1.18) : Math.round(buttonSize * 1.18)
    readonly property real margin: Math.max(10, Math.min(40, Math.round(minDim * 0.04)))
    readonly property string corner: appearance.clock_corner || "topRight"
    readonly property string transitionName: appearance.transition || "kenburns"
    readonly property int fadeMs: transitionName === "none" ? 0 : (transitionName === "fade" ? 750 : 1200)
    readonly property real dimOpacity: Math.max(0, Math.min(0.85, Number(appearance.dim) || 0))
    // La hora solo se muestra en la ventana grande/pantalla completa y se esconde sola hasta pasar el ratón.
    readonly property bool showClockBlock: root.hostWindow && (appearance.show_clock === true || appearance.show_date === true || (appearance.show_weather === true && weatherInfo !== null))
    readonly property bool controlsVisibleNow: root.viewState === "ready" && (root.controlsShown || root.paused)

    readonly property string timeText: {
        if (appearance.use_24h !== false) return Qt.formatTime(now, "HH:mm");
        return Qt.formatTime(now, "h:mm") + (now.getHours() < 12 ? " a. m." : " p. m.");
    }
    readonly property string dateText: {
        var days = ["domingo", "lunes", "martes", "miércoles", "jueves", "viernes", "sábado"];
        var months = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
        return days[now.getDay()] + ", " + now.getDate() + " de " + months[now.getMonth()];
    }
    readonly property string weatherText: {
        if (weatherInfo === null) return "";
        var w = weatherInfo;
        var map = { "sun": "☀️", "partly": "⛅", "cloud": "☁️", "fog": "🌫️", "rain": "🌧️", "snow": "❄️", "showers": "🌦️", "thunder": "⛈️" };
        var ic = w.icon || "cloud";
        var glyph = map[ic] || "🌡️";
        if (w.is_day === false && (ic === "sun" || ic === "partly")) glyph = "🌙";
        return glyph + " " + Math.round(Number(w.temperature)) + "° " + (w.description || "");
    }
    readonly property string infoText: {
        var p = currentPhoto;
        if (!p || appearance.show_photo_info === false || viewState !== "ready") return "";
        var parts = [];
        var album = p.album ? String(p.album) : (p.provider === "picker" ? "Google Fotos" : "");
        if (album.length > 0) parts.push(album);
        var date = formatPhotoDate(p.date);
        if (date.length > 0) parts.push(date);
        return parts.join(" · ");
    }

    // ------------------------------------------- iconos vectoriales (sin emojis)
    component VectorIcon: Canvas {
        id: vi
        property string name: ""
        property color color: "#ffffff"
        antialiasing: true
        onColorChanged: requestPaint()
        onNameChanged: requestPaint()
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        onPaint: {
            var ctx = getContext("2d");
            ctx.reset();
            var w = width, h = height;
            ctx.fillStyle = vi.color;
            ctx.strokeStyle = vi.color;
            ctx.lineCap = "round";
            ctx.lineJoin = "round";

            if (vi.name === "play") {
                ctx.beginPath();
                ctx.moveTo(w * 0.30, h * 0.18);
                ctx.lineTo(w * 0.80, h * 0.50);
                ctx.lineTo(w * 0.30, h * 0.82);
                ctx.closePath();
                ctx.fill();
            } else if (vi.name === "pause") {
                var bw = Math.max(2, w * 0.22);
                var bh = h * 0.60;
                var y = (h - bh) / 2;
                ctx.beginPath();
                ctx.roundedRect(w * 0.22, y, bw, bh, bw * 0.35, bw * 0.35);
                ctx.roundedRect(w * 0.56, y, bw, bh, bw * 0.35, bw * 0.35);
                ctx.fill();
            } else if (vi.name === "prev") {
                var barW = Math.max(2, w * 0.11);
                ctx.beginPath();
                ctx.roundedRect(w * 0.18, h * 0.22, barW, h * 0.56, barW * 0.4, barW * 0.4);
                ctx.fill();
                ctx.beginPath();
                ctx.moveTo(w * 0.78, h * 0.22);
                ctx.lineTo(w * 0.34, h * 0.50);
                ctx.lineTo(w * 0.78, h * 0.78);
                ctx.closePath();
                ctx.fill();
            } else if (vi.name === "next") {
                var nbarW = Math.max(2, w * 0.11);
                ctx.beginPath();
                ctx.roundedRect(w * 0.71, h * 0.22, nbarW, h * 0.56, nbarW * 0.4, nbarW * 0.4);
                ctx.fill();
                ctx.beginPath();
                ctx.moveTo(w * 0.22, h * 0.22);
                ctx.lineTo(w * 0.66, h * 0.50);
                ctx.lineTo(w * 0.22, h * 0.78);
                ctx.closePath();
                ctx.fill();
            } else if (vi.name === "fullscreen") {
                ctx.lineWidth = Math.max(1.8, w * 0.10);
                var p = w * 0.20, l = w * 0.22, r = w * 0.80;
                ctx.beginPath();
                ctx.moveTo(p, p + l); ctx.lineTo(p, p); ctx.lineTo(p + l, p);
                ctx.moveTo(r - l, p); ctx.lineTo(r, p); ctx.lineTo(r, p + l);
                ctx.moveTo(p, r - l); ctx.lineTo(p, r); ctx.lineTo(p + l, r);
                ctx.moveTo(r - l, r); ctx.lineTo(r, r); ctx.lineTo(r, r - l);
                ctx.stroke();
            } else if (vi.name === "settings") {
                // Icono de ajustes minimalista (engranaje suave)
                var cx = w / 2, cy = h / 2;
                ctx.lineWidth = Math.max(1.8, w * 0.10);
                var outerR = w * 0.34, toothR = w * 0.42;
                for (var i = 0; i < 6; i++) {
                    var a = i * Math.PI / 3;
                    ctx.beginPath();
                    ctx.moveTo(cx + Math.cos(a) * (outerR * 0.85), cy + Math.sin(a) * (outerR * 0.85));
                    ctx.lineTo(cx + Math.cos(a) * toothR, cy + Math.sin(a) * toothR);
                    ctx.stroke();
                }
                ctx.beginPath();
                ctx.arc(cx, cy, outerR * 0.76, 0, Math.PI * 2);
                ctx.stroke();
                ctx.beginPath();
                ctx.arc(cx, cy, outerR * 0.28, 0, Math.PI * 2);
                ctx.fill();
            }
        }
    }

    // ------------------------------------------------- componentes reutilizables
    component PlayerButton: Rectangle {
        id: pb
        property string iconName: ""
        property bool primary: false
        property real size: root.buttonSize
        signal activated()

        width: pb.size
        height: pb.size
        radius: width / 2
        color: pb.primary
            ? (pbArea.pressed ? root.accentPressed : (pbArea.containsMouse ? root.accentHover : root.accentColor))
            : (pbArea.pressed ? Qt.rgba(1, 1, 1, 0.26) : (pbArea.containsMouse ? Qt.rgba(1, 1, 1, 0.16) : "transparent"))
        border.width: pb.primary ? 0 : (pbArea.containsMouse ? 1 : 0)
        border.color: Qt.rgba(1, 1, 1, 0.22)
        scale: pbArea.pressed ? 0.90 : (pbArea.containsMouse ? 1.07 : 1.0)
        Behavior on scale { NumberAnimation { duration: 120; easing.type: Easing.OutCubic } }
        Behavior on color { ColorAnimation { duration: 120 } }

        VectorIcon {
            anchors.centerIn: parent
            width: Math.round(pb.width * (pb.primary ? 0.50 : 0.48))
            height: width
            name: pb.iconName
            color: pb.primary ? root.accentText : "#f5f7ff"
        }

        MouseArea {
            id: pbArea
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onEntered: if (root.controlsVisibleNow) root.onUserActivity()
            onPositionChanged: if (root.controlsVisibleNow) root.onUserActivity()
            onClicked: {
                pb.activated();
                root.onUserActivity();
            }
        }
    }

    component CardButton: Rectangle {
        id: cb
        property string text: ""
        property bool primary: false
        signal activated()
        width: cbLabel.implicitWidth + (root.compact ? 22 : 34)
        height: root.compact ? 32 : 40
        radius: height / 2
        color: cb.primary
            ? (cbArea.pressed ? root.accentPressed : (cbArea.containsMouse ? root.accentHover : root.accentColor))
            : (cbArea.containsMouse ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(1, 1, 1, 0.08))
        border.width: cb.primary ? 0 : 1
        border.color: cbArea.containsMouse ? root.accentBorder : Qt.rgba(1, 1, 1, 0.16)
        scale: cbArea.pressed ? 0.95 : 1.0
        Behavior on scale { NumberAnimation { duration: 90 } }
        Behavior on color { ColorAnimation { duration: 120 } }
        Text {
            id: cbLabel
            anchors.centerIn: parent
            text: cb.text
            color: cb.primary ? root.accentText : "#f5f7ff"
            font.pixelSize: root.compact ? 11 : 13
            font.weight: Font.DemiBold
        }
        MouseArea {
            id: cbArea
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: cb.activated()
        }
    }

    // ----------------------------------------------------------- estado interno
    property var history: []
    property int loadSeq: 0
    property bool readyToLoad: false

    function layerById(layer) { return layer === 0 ? slideA : slideB; }
    function activeSlide() { return layerById(root.activeLayer); }
    function inactiveSlide() { return layerById(root.activeLayer === 0 ? 1 : 0); }
    function inactiveLayerId() { return root.activeLayer === 0 ? 1 : 0; }

    function formatPhotoDate(ms) {
        if (!ms) return "";
        var d = new Date(Number(ms));
        if (isNaN(d.getTime())) return "";
        var months = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sept", "oct", "nov", "dic"];
        return d.getDate() + " " + months[d.getMonth()] + " " + d.getFullYear();
    }

    function computeImageWidth() {
        var w = Math.max(root.width, root.height * 1.25, 640);
        var rounded = Math.ceil(w / 160) * 160;
        return Math.max(640, Math.min(3200, rounded));
    }

    function computeFitMode(photo) {
        var mode = root.appearance.fit_mode || "auto";
        if (mode === "cover") return 0;
        if (mode === "contain") return 1;
        // En el widget (como el marco/widget de Fotos de Android) rellenamos siempre
        // el recuadro completo para que nunca salgan fotos pequeñitas en formatos cuadrados.
        if (!root.hostWindow) return 0;
        // En pantalla completa solo evitamos recortes extremos (p. ej. vertical muy estrecha en 16:9).
        var pw = photo && photo.width ? Number(photo.width) : 0;
        var ph = photo && photo.height ? Number(photo.height) : 0;
        if (pw > 0 && ph > 0 && root.width > 0 && root.height > 0) {
            var pa = pw / ph;
            var fa = root.width / root.height;
            var diff = Math.max(pa / fa, fa / pa);
            if (diff > 1.65) return 1;
        }
        return 0;
    }

    function nextInterval() {
        var secs = Number(root.appearance.slide_interval);
        if (!(secs >= 5)) secs = 20;
        return Math.round(Math.min(3600, Math.max(5, secs)) * 1000);
    }

    function stopNextTimer() {
        nextTimer.stop();
        retryTimer.stop();
        progressAnim.stop();
    }

    function ensureNextTimer(restart) {
        if (root.paused || !root.active || root.viewState !== "ready" || root.photos.length < 2) {
            nextTimer.stop();
            progressAnim.stop();
            return;
        }
        if (nextTimer.running && restart !== true) return;
        var iv = nextInterval();
        nextTimer.interval = iv;
        nextTimer.restart();
        progressAnim.stop();
        root.slideProgress = 0.0;
        progressAnim.from = 0.0;
        progressAnim.to = 1.0;
        progressAnim.duration = iv;
        progressAnim.start();
    }

    function chooseIndex(base, direction) {
        var n = root.photos.length;
        if (n <= 1) return 0;
        if (direction < 0) {
            while (root.history.length > 0) {
                var h = root.history.pop();
                if (h >= 0 && h < n && h !== base) return h;
            }
            if (root.appearance.shuffle === true) {
                var back = Math.floor(Math.random() * (n - 1));
                if (back >= base) back += 1;
                return back;
            }
            return (base - 1 + n) % n;
        }
        if (root.appearance.shuffle === true) {
            var idx = Math.floor(Math.random() * (n - 1));
            if (idx >= base) idx += 1;
            return idx;
        }
        return (base + 1) % n;
    }

    function loadPhoto(index, direction, instant) {
        var n = root.photos.length;
        if (n === 0) return;
        index = ((index % n) + n) % n;
        var photo = root.photos[index];
        if (!photo) return;
        var target = root.inactiveSlide();
        retryTimer.stop();
        fadeEndTimer.stop();
        root.pendingPhoto = photo;
        root.pendingIndex = index;
        root.pendingDirection = direction >= 0 ? 1 : -1;
        root.pendingInstant = !!instant;
        root.loadingPhoto = true;
        target.fadeTo(0, 0);
        target.prepare();
        var fit = root.computeFitMode(photo);
        target.fitMode = fit;
        target.kenBurnsActive = root.transitionName === "kenburns";
        target.kenBurnsForward = root.pendingDirection >= 0;
        target.kenBurnsDuration = Math.max(8000, root.nextInterval() + 1500);
        var arQuery = "";
        if (fit === 0 && root.width > 0 && root.height > 0) {
            var ar = Math.max(0.4, Math.min(3.0, Math.round((root.width / root.height) * 10) / 10));
            arQuery = "&ar=" + ar.toFixed(1);
        }
        target.imageSource = root.backendUrl + photo.path + "?w=" + root.imageWidth + arQuery + "&n=" + (++root.loadSeq);
    }

    function next(fromUser) {
        if (root.viewState === "error" || root.viewState === "empty" || root.photos.length < 2) return;
        var base = root.loadingPhoto && root.pendingIndex >= 0 ? root.pendingIndex : root.currentIndex;
        if (base < 0) return;
        if (root.history.length === 0 || root.history[root.history.length - 1] !== root.currentIndex) {
            root.history.push(root.currentIndex);
            if (root.history.length > 50) root.history.shift();
        }
        root.loadPhoto(root.chooseIndex(base, 1), 1, false);
        if (fromUser === true) root.onUserActivity();
    }

    function previous(fromUser) {
        if (root.viewState === "error" || root.viewState === "empty" || root.photos.length < 2) return;
        var base = root.loadingPhoto && root.pendingIndex >= 0 ? root.pendingIndex : root.currentIndex;
        if (base < 0) return;
        root.loadPhoto(root.chooseIndex(base, -1), -1, false);
        if (fromUser === true) root.onUserActivity();
    }

    function onLayerReady(layer) {
        if (!root.loadingPhoto || layer !== root.inactiveLayerId() || !root.pendingPhoto) return;
        root.finishLoad();
    }

    function finishLoad() {
        var targetLayerId = root.inactiveLayerId();
        var target = root.layerById(targetLayerId);
        var other = root.activeSlide();
        var photo = root.pendingPhoto;
        if (!photo) { root.loadingPhoto = false; return; }
        var instant = root.pendingInstant || root.fadeMs <= 0;
        root.loadingPhoto = false;
        root.failureCount = 0;
        root.pendingInstant = false;
        var idx = -1;
        for (var i = 0; i < root.photos.length; i++) {
            if (root.photos[i].id === photo.id) { idx = i; photo = root.photos[i]; break; }
        }
        root.currentIndex = idx >= 0 ? idx : root.pendingIndex;
        root.currentPhoto = photo;
        root.pendingIndex = -1;
        root.pendingPhoto = null;
        fadeEndTimer.stop();
        target.z = 2;
        other.z = 1;
        target.fadeTo(1, instant ? 0 : root.fadeMs);
        if (instant) {
            other.fadeTo(0, 0);
            other.z = 0;
        } else {
            fadeEndTimer.interval = root.fadeMs + 80;
            fadeEndTimer.restart();
        }
        root.activeLayer = targetLayerId;
        root.viewState = "ready";
        root.backendUnreachable = false;
        root.errorMessage = "";
        root.ensureNextTimer(true);
    }

    function onLayerFailed(layer) {
        if (layer !== root.inactiveLayerId() || !root.pendingPhoto) return;
        var wasInstant = root.pendingInstant;
        var failedIndex = root.pendingIndex;
        root.loadingPhoto = false;
        root.pendingPhoto = null;
        root.failureCount += 1;
        var available = root.photos.length;
        if (root.currentPhoto !== null && root.viewState === "ready") {
            root.failureCount = 0;
            retryTimer.restart();
            return;
        }
        if (available > 1 && root.failureCount < Math.min(available, 5)) {
            root.loadPhoto((failedIndex + 1) % available, 1, wasInstant);
            return;
        }
        root.failureCount = 0;
        root.backendUnreachable = false;
        root.errorMessage = "No se pudieron cargar las fotos. Comprueba la conexión y vuelve a intentarlo.";
        root.viewState = "error";
        root.stopNextTimer();
    }

    function togglePause() {
        if (root.viewState !== "ready") return;
        root.paused = !root.paused;
        if (root.paused) {
            nextTimer.stop();
            retryTimer.stop();
            progressAnim.pause();
        } else {
            root.ensureNextTimer(true);
        }
        root.onUserActivity();
    }

    function retry() {
        root.errorMessage = "";
        root.backendUnreachable = false;
        root.failureCount = 0;
        root.viewState = "loading";
        root.stopNextTimer();
        root.refreshData(true);
    }

    function showNotice(text) {
        root.noticeText = text;
        noticeTimer.restart();
    }

    function openSettings() {
        Qt.openUrlExternally(root.backendUrl + "/");
    }

    function toggleFullscreen() {
        if (root.hostWindow) {
            root.fullscreenToggleRequested();
            return;
        }
        var xhr = new XMLHttpRequest();
        var finished = false;
        xhr.open("POST", root.backendUrl + "/api/frame/open");
        xhr.setRequestHeader("Content-Type", "application/json");
        xhr.timeout = 15000;
        xhr.onreadystatechange = function() {
            if (xhr.readyState !== XMLHttpRequest.DONE || finished) return;
            finished = true;
            if (xhr.status >= 200 && xhr.status < 300) return;
            var msg = "No se pudo abrir la pantalla completa.";
            try {
                var d = JSON.parse(xhr.responseText);
                if (d && d.error) msg = d.error;
            } catch (e) { /* respuesta sin JSON */ }
            root.showNotice(msg);
        };
        xhr.ontimeout = function() {
            if (finished) return;
            finished = true;
            root.showNotice("El servicio local tardó demasiado en responder.");
        };
        try {
            xhr.send(JSON.stringify({ fullscreen: true }));
        } catch (e) {
            root.showNotice("No se pudo contactar con el servicio local.");
        }
    }

    function onUserActivity() {
        if (root.viewState !== "ready") return;
        root.controlsShown = true;
        hideControlsTimer.restart();
    }

    // ------------------------------------------------------------------ red
    function apiGet(path, callback) {
        var xhr = new XMLHttpRequest();
        var finished = false;
        function finish(err, data) {
            if (finished) return;
            finished = true;
            callback(err, data);
        }
        xhr.open("GET", root.backendUrl + path);
        xhr.timeout = 15000;
        xhr.onreadystatechange = function() {
            if (xhr.readyState !== XMLHttpRequest.DONE) return;
            if (xhr.status >= 200 && xhr.status < 300) {
                try { finish(null, JSON.parse(xhr.responseText)); }
                catch (e) { finish("respuesta inválida"); }
            } else if (xhr.status === 0) {
                finish("unreachable");
            } else {
                finish("HTTP " + xhr.status);
            }
        };
        xhr.ontimeout = function() { finish("timeout"); };
        xhr.onerror = function() { finish("unreachable"); };
        try { xhr.send(); } catch (e) { finish("unreachable"); }
    }

    function requestWeather() {
        if (root.appearance.show_weather !== true) {
            root.weatherInfo = null;
            return;
        }
        apiGet("/api/weather", function(err, data) {
            if (err || !data || data.enabled !== true || data.available !== true) {
                root.weatherInfo = null;
            } else {
                root.weatherInfo = data;
            }
        });
    }

    function refreshData(initial) {
        var wantInitial = initial === true;
        apiGet("/api/slideshow", function(err, data) {
            if (err) {
                if (wantInitial || root.photos.length === 0) {
                    root.backendUnreachable = (err === "unreachable" || err === "timeout");
                    root.errorMessage = root.backendUnreachable
                        ? ("No se pudo conectar con el servicio Marco de Fotos en " + root.backendUrl + ".")
                        : ("El servicio Marco de Fotos respondió con un error (" + err + ").");
                    root.viewState = "error";
                    root.stopNextTimer();
                }
                return;
            }
            root.applySlideshow(data, wantInitial);
        });
    }

    function applySlideshow(data, initial) {
        var incoming = (data && data.photos) ? data.photos : [];
        if (data && data.appearance) root.appearance = data.appearance;
        root.revision = (data && data.revision) ? data.revision : 0;
        root.photos = incoming;
        if (root.appearance.show_weather === true) root.requestWeather();
        else root.weatherInfo = null;

        if (incoming.length === 0) {
            root.stopNextTimer();
            fadeEndTimer.stop();
            root.loadingPhoto = false;
            root.pendingPhoto = null;
            root.pendingIndex = -1;
            root.currentPhoto = null;
            root.currentIndex = -1;
            root.history = [];
            root.slideProgress = 0.0;
            slideA.fadeTo(0, 0);
            slideB.fadeTo(0, 0);
            slideA.imageSource = "";
            slideB.imageSource = "";
            root.viewState = "empty";
            root.backendUnreachable = false;
            root.paused = false;
            return;
        }
        if (root.loadingPhoto) return;

        if (!initial && root.currentPhoto !== null) {
            var idx = -1;
            for (var i = 0; i < incoming.length; i++) {
                if (incoming[i].id === root.currentPhoto.id) { idx = i; break; }
            }
            if (idx >= 0) {
                root.currentIndex = idx;
                root.currentPhoto = incoming[idx];
                root.viewState = "ready";
                root.ensureNextTimer(false);
                return;
            }
        }
        root.history = [];
        root.failureCount = 0;
        var start = 0;
        if (root.appearance.shuffle === true && incoming.length > 1) start = Math.floor(Math.random() * incoming.length);
        root.loadPhoto(start, 1, false);
    }

    // ------------------------------------------------------------- temporizadores
    NumberAnimation {
        id: progressAnim
        target: root
        property: "slideProgress"
        from: 0.0
        to: 1.0
        duration: 20000
    }
    Timer {
        id: nextTimer
        repeat: true
        onTriggered: root.next()
    }
    Timer {
        id: retryTimer
        interval: 15000
        repeat: false
        onTriggered: root.next()
    }
    Timer {
        id: fadeEndTimer
        repeat: false
        onTriggered: {
            if (root.loadingPhoto) return;
            var old = root.inactiveSlide();
            old.fadeTo(0, 0);
            old.z = 0;
            old.imageSource = "";
        }
    }
    Timer {
        id: hideControlsTimer
        interval: 2800
        repeat: false
        onTriggered: { if (!root.paused) root.controlsShown = false; }
    }
    Timer {
        id: noticeTimer
        interval: 5000
        repeat: false
        onTriggered: root.noticeText = ""
    }
    Timer {
        id: clockTimer
        interval: 1000
        repeat: true
        triggeredOnStart: true
        running: root.active && root.hostWindow
        onTriggered: root.now = new Date()
    }
    Timer {
        id: periodicTimer
        interval: 60000
        repeat: true
        running: root.active
        onTriggered: { if (root.viewState !== "loading") root.refreshData(false); }
    }
    Timer {
        id: sizeDebounce
        interval: 700
        repeat: false
        onTriggered: {
            var w = root.computeImageWidth();
            if (w === root.imageWidth) return;
            if (root.loadingPhoto || root.currentPhoto === null || root.viewState !== "ready") {
                root.imageWidth = w;
                return;
            }
            root.imageWidth = w;
            root.loadPhoto(root.currentIndex, 1, true);
        }
    }

    // -------------------------------------------------------------- ciclo de vida
    onBackendUrlChanged: {
        if (!root.readyToLoad) return;
        root.stopNextTimer();
        fadeEndTimer.stop();
        root.loadingPhoto = false;
        root.pendingPhoto = null;
        root.currentPhoto = null;
        root.currentIndex = -1;
        root.photos = [];
        root.history = [];
        root.paused = false;
        root.slideProgress = 0.0;
        slideA.fadeTo(0, 0);
        slideB.fadeTo(0, 0);
        slideA.imageSource = "";
        slideB.imageSource = "";
        root.viewState = "loading";
        root.refreshData(true);
    }

    Component.onCompleted: {
        root.readyToLoad = true;
        root.imageWidth = root.computeImageWidth();
        root.refreshData(true);
        root.forceActiveFocus();
        // Al abrir en modo grande, mostramos brevemente hora y controles y luego se esconden solos.
        if (root.hostWindow) {
            root.controlsShown = true;
            hideControlsTimer.restart();
        }
    }
    onHostWindowChanged: {
        if (root.hostWindow) {
            root.controlsShown = true;
            hideControlsTimer.restart();
        } else {
            root.controlsShown = false;
        }
        sizeDebounce.restart();
    }
    onActiveChanged: {
        if (root.active) {
            root.now = new Date();
            root.refreshData(false);
            root.ensureNextTimer(false);
        } else {
            root.stopNextTimer();
        }
    }
    onWidthChanged: sizeDebounce.restart()
    onHeightChanged: sizeDebounce.restart()

    Keys.onPressed: function(event) {
        if (event.key === Qt.Key_Left) { root.previous(true); event.accepted = true; }
        else if (event.key === Qt.Key_Right) { root.next(true); event.accepted = true; }
        else if (event.key === Qt.Key_Space) { root.togglePause(); event.accepted = true; }
        else if (event.key === Qt.Key_F) { root.toggleFullscreen(); event.accepted = true; }
        else if (event.key === Qt.Key_Escape && root.hostWindow) { root.quitRequested(); event.accepted = true; }
    }

    // ===================================================== máscara redondeada
    Item {
        id: roundedMask
        width: root.width
        height: root.height
        visible: false
        layer.enabled: root.frameRadius > 0
        layer.smooth: true
        Rectangle {
            anchors.fill: parent
            radius: root.frameRadius
            color: "#ffffff"
            antialiasing: true
        }
    }

    // ==================================================== contenido recortado
    Item {
        id: contentLayer
        anchors.fill: parent
        visible: root.frameRadius <= 0
        layer.enabled: root.frameRadius > 0

        Rectangle {
            anchors.fill: parent
            z: 0
            color: "#0b0e14"
        }

        Slide {
            id: slideA
            anchors.fill: parent
            z: 0
            opacity: 0
            motionPaused: root.paused || !root.active
            onImageReady: root.onLayerReady(0)
            onImageFailed: root.onLayerFailed(0)
        }
        Slide {
            id: slideB
            anchors.fill: parent
            z: 0
            opacity: 0
            motionPaused: root.paused || !root.active
            onImageReady: root.onLayerReady(1)
            onImageFailed: root.onLayerFailed(1)
        }

        // Oscurecido configurable
        Rectangle {
            anchors.fill: parent
            z: 3
            color: "#000000"
            opacity: root.dimOpacity
            visible: root.viewState === "ready"
        }

        // Degradado suave superior/inferior solo cuando se muestran controles/hora
        Rectangle {
            anchors.fill: parent
            z: 4
            visible: root.viewState === "ready"
            opacity: root.controlsVisibleNow ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 260; easing.type: Easing.OutCubic } }
            gradient: Gradient {
                GradientStop { position: 0.0; color: "#5c000000" }
                GradientStop { position: 0.24; color: "#00000000" }
                GradientStop { position: 0.65; color: "#00000000" }
                GradientStop { position: 1.0; color: "#99000000" }
            }
        }
    }

    MultiEffect {
        anchors.fill: parent
        z: 1
        source: contentLayer
        visible: root.frameRadius > 0
        maskEnabled: true
        maskSource: roundedMask
        maskThresholdMin: 0.5
        maskSpreadAtMin: 1.0
    }

    // Borde sutil tipo cristal para el widget redondeado
    Rectangle {
        anchors.fill: parent
        z: 15
        visible: root.frameRadius > 0
        radius: root.frameRadius
        color: "transparent"
        antialiasing: true
        border.width: root.controlsVisibleNow ? 1.5 : 1
        border.color: root.controlsVisibleNow ? root.accentBorder : Qt.rgba(1, 1, 1, 0.16)
        Behavior on border.color { ColorAnimation { duration: 220 } }
    }

    // =========================================== hora (solo en grande/max)
    Rectangle {
        id: clockBox
        z: 8
        visible: root.showClockBlock && root.viewState === "ready" && opacity > 0.01
        opacity: root.controlsVisibleNow ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 260; easing.type: Easing.OutCubic } }

        readonly property bool onRight: root.corner === "topRight" || root.corner === "bottomRight"
        readonly property bool onBottom: root.corner === "bottomRight" || root.corner === "bottomLeft"
        readonly property real extraBottom: onBottom ? (playerBar.height + root.margin + 10) : 0

        width: clockColumn.implicitWidth + 32
        height: clockColumn.implicitHeight + 22
        radius: 20
        color: Qt.rgba(0.05, 0.06, 0.09, 0.56)
        border.width: 1
        border.color: Qt.rgba(1, 1, 1, 0.16)

        x: onRight ? root.width - width - root.margin : root.margin
        y: (onBottom ? root.height - height - root.margin - extraBottom : root.margin) + (root.controlsVisibleNow ? 0 : (onBottom ? 8 : -8))
        Behavior on y { NumberAnimation { duration: 260; easing.type: Easing.OutCubic } }

        Column {
            id: clockColumn
            anchors.centerIn: parent
            spacing: Math.max(2, Math.round(root.clockSize * 0.04))

            Text {
                visible: root.appearance.show_clock === true
                text: root.timeText
                color: "#ffffff"
                font.pixelSize: root.clockSize
                font.weight: Font.DemiBold
                textFormat: Text.PlainText
            }
            Row {
                spacing: 8
                visible: root.appearance.show_date === true || (root.appearance.show_weather === true && root.weatherInfo !== null)
                Rectangle {
                    width: 4
                    height: Math.max(12, root.dateSize)
                    radius: 2
                    color: root.accentColor
                    anchors.verticalCenter: parent.verticalCenter
                }
                Column {
                    spacing: 1
                    Text {
                        visible: root.appearance.show_date === true
                        text: root.dateText
                        color: "#f2f4fa"
                        font.pixelSize: root.dateSize
                        font.weight: Font.Medium
                        textFormat: Text.PlainText
                    }
                    Text {
                        visible: root.appearance.show_weather === true && root.weatherInfo !== null
                        text: root.weatherText
                        color: "#e2e6f0"
                        font.pixelSize: root.weatherSize
                        font.weight: Font.Normal
                        textFormat: Text.PlainText
                    }
                }
            }
        }
    }

    // Aviso de pausa (arriba al centro)
    Rectangle {
        visible: root.paused && root.viewState === "ready" && root.noticeText === ""
        z: 30
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: parent.top
        anchors.topMargin: root.margin
        width: pausedRow.implicitWidth + 24
        height: pausedRow.implicitHeight + 12
        radius: height / 2
        color: Qt.rgba(0.06, 0.07, 0.11, 0.72)
        border.width: 1
        border.color: root.accentBorder

        Row {
            id: pausedRow
            anchors.centerIn: parent
            spacing: 7
            Rectangle {
                width: 8
                height: 8
                radius: 4
                color: root.accentColor
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                text: "Pausado"
                color: "#ffffff"
                font.pixelSize: root.compact ? 11 : 13
                font.weight: Font.DemiBold
            }
        }
    }

    // Avisos breves
    Rectangle {
        visible: root.noticeText !== ""
        z: 30
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: parent.top
        anchors.topMargin: root.margin
        width: Math.min(root.width - 24, noticeLabel.implicitWidth + 32)
        height: noticeLabel.implicitHeight + 16
        radius: height / 2
        color: Qt.rgba(0.10, 0.08, 0.10, 0.90)
        border.width: 1
        border.color: "#ff6b6b"
        Text {
            id: noticeLabel
            anchors.centerIn: parent
            width: Math.min(implicitWidth, root.width - 60)
            elide: Text.ElideRight
            text: root.noticeText
            color: "#ffd6d6"
            font.pixelSize: root.compact ? 10 : 13
        }
    }

    // Zona sensible al ratón: doble clic abre pantalla completa, rueda cambia de foto
    MouseArea {
        id: rootMouse
        anchors.fill: parent
        z: 6
        acceptedButtons: Qt.LeftButton
        onClicked: root.onUserActivity()
        onDoubleClicked: root.toggleFullscreen()
        onWheel: function(wheel) {
            if (wheel.angleDelta.y < 0) root.next(true);
            else if (wheel.angleDelta.y > 0) root.previous(true);
        }
    }

    // HoverHandler global: no interfiere con los botones internos
    HoverHandler {
        id: frameHover
        onHoveredChanged: {
            if (hovered) {
                root.onUserActivity();
            } else if (!root.paused) {
                root.controlsShown = false;
                hideControlsTimer.stop();
            }
        }
        onPointChanged: if (hovered) root.onUserActivity()
    }

    // ===================================== controles estilo reproductor de vídeo
    Rectangle {
        id: playerBar
        z: 10
        visible: root.viewState === "ready" && opacity > 0.01
        enabled: root.controlsVisibleNow
        opacity: root.controlsVisibleNow ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 240; easing.type: Easing.OutCubic } }

        readonly property real sidePad: root.compact ? 10 : 18
        readonly property real barBottomMargin: root.compact ? Math.max(10, Math.round(root.margin * 0.8)) : root.margin
        readonly property real targetWidth: root.compact
            ? Math.min(root.width - sidePad * 2, controlsCenter.implicitWidth + 24)
            : Math.min(root.width - sidePad * 2, 760)

        width: Math.max(180, targetWidth)
        height: root.playButtonSize + (root.compact ? 22 : 28)
        radius: Math.min(20, height * 0.34)
        color: Qt.rgba(0.06, 0.07, 0.11, 0.72)
        border.width: 1
        border.color: Qt.rgba(1, 1, 1, 0.15)

        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: barBottomMargin + (root.controlsVisibleNow ? 0 : -10)
        Behavior on anchors.bottomMargin { NumberAnimation { duration: 240; easing.type: Easing.OutCubic } }

        // Barra de progreso de la diapositiva (con color de acento KDE)
        Item {
            id: progressTrack
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.leftMargin: 16
            anchors.rightMargin: 16
            anchors.topMargin: 8
            height: 6
            visible: root.photos.length > 1

            Rectangle {
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                height: 3
                radius: 1.5
                color: Qt.rgba(1, 1, 1, 0.22)
            }
            Rectangle {
                id: progressFill
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                width: Math.max(0, Math.min(parent.width, parent.width * root.slideProgress))
                height: 3
                radius: 1.5
                color: root.accentColor
            }
            Rectangle {
                anchors.verticalCenter: parent.verticalCenter
                x: Math.max(0, Math.min(parent.width - width, progressFill.width - width / 2))
                width: 8
                height: 8
                radius: 4
                color: root.accentColor
                border.width: 1
                border.color: "#ffffff"
            }
        }

        // Info de foto (izquierda, solo en vista amplia)
        Item {
            visible: !root.compact && root.infoText !== ""
            anchors.left: parent.left
            anchors.leftMargin: 18
            anchors.right: controlsCenter.left
            anchors.rightMargin: 14
            anchors.verticalCenter: parent.verticalCenter
            anchors.verticalCenterOffset: 5
            height: Math.max(18, root.infoSize + 6)
            clip: true

            Rectangle {
                id: infoDot
                width: 6
                height: 6
                radius: 3
                color: root.accentColor
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                anchors.left: infoDot.right
                anchors.leftMargin: 7
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                text: root.infoText
                color: "#e6e9f2"
                font.pixelSize: root.infoSize
                font.weight: Font.Medium
                elide: Text.ElideRight
                textFormat: Text.PlainText
            }
        }

        // Controles centrales de reproducción
        Row {
            id: controlsCenter
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.verticalCenter: parent.verticalCenter
            anchors.verticalCenterOffset: 5
            spacing: root.compact ? 8 : 12

            PlayerButton {
                iconName: "prev"
                anchors.verticalCenter: parent.verticalCenter
                onActivated: root.previous(true)
            }
            PlayerButton {
                iconName: root.paused ? "play" : "pause"
                primary: true
                size: root.playButtonSize
                anchors.verticalCenter: parent.verticalCenter
                onActivated: root.togglePause()
            }
            PlayerButton {
                iconName: "next"
                anchors.verticalCenter: parent.verticalCenter
                onActivated: root.next(true)
            }
            PlayerButton {
                visible: root.compact
                iconName: "fullscreen"
                anchors.verticalCenter: parent.verticalCenter
                onActivated: root.toggleFullscreen()
            }
            PlayerButton {
                visible: root.compact
                iconName: "settings"
                anchors.verticalCenter: parent.verticalCenter
                onActivated: root.openSettings()
            }
        }

        // Controles de pantalla completa y ajustes (derecha, solo en vista amplia)
        Row {
            visible: !root.compact
            anchors.right: parent.right
            anchors.rightMargin: 14
            anchors.verticalCenter: parent.verticalCenter
            anchors.verticalCenterOffset: 5
            spacing: 6

            PlayerButton {
                iconName: "fullscreen"
                anchors.verticalCenter: parent.verticalCenter
                onActivated: root.toggleFullscreen()
            }
            PlayerButton {
                iconName: "settings"
                anchors.verticalCenter: parent.verticalCenter
                onActivated: root.openSettings()
            }
        }
    }

    // ===================================== estados: cargando, sin fotos, error
    Item {
        id: statusLayer
        anchors.fill: parent
        z: 20
        visible: root.viewState !== "ready"

        Rectangle {
            id: statusCard
            anchors.centerIn: parent
            width: Math.max(140, Math.min(root.width - 24, 540))
            height: Math.min(Math.max(90, root.height - 24), statusColumn.implicitHeight + statusCard.pad * 2)
            radius: root.compact ? 16 : 22
            color: Qt.rgba(0.08, 0.09, 0.13, 0.94)
            border.width: 1
            border.color: root.accentBorder
            clip: true

            readonly property real pad: root.compact ? 14 : 28

            Column {
                id: statusColumn
                anchors.horizontalCenter: parent.horizontalCenter
                y: statusCard.pad
                width: statusCard.width - statusCard.pad * 2
                spacing: root.compact ? 8 : 12

                Item {
                    visible: root.viewState === "loading"
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: root.compact ? 30 : 44
                    height: width
                    Rectangle {
                        anchors.fill: parent
                        radius: width / 2
                        color: "transparent"
                        border.width: Math.max(3, Math.round(width * 0.1))
                        border.color: root.accentSoft
                    }
                    Rectangle {
                        width: Math.round(parent.width * 0.28)
                        height: width
                        radius: width / 2
                        color: root.accentColor
                        anchors.horizontalCenter: parent.horizontalCenter
                        y: -Math.round(width * 0.14)
                    }
                    RotationAnimator on rotation {
                        from: 0
                        to: 360
                        duration: 950
                        loops: Animation.Infinite
                        running: root.viewState === "loading"
                    }
                }

                Text {
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    color: "#ffffff"
                    font.pixelSize: root.compact ? 15 : 22
                    font.weight: Font.DemiBold
                    text: root.viewState === "loading" ? "Cargando fotos…" : (root.viewState === "empty" ? "Aún no hay fotos" : "No se puede mostrar el marco")
                }

                Text {
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    color: "#c2c7d6"
                    font.pixelSize: root.compact ? 11 : 14
                    lineHeight: 1.25
                    text: {
                        if (root.viewState === "loading") return "Conectando con el servicio local de Marco de Fotos…";
                        if (root.viewState === "empty") return "Añade tus fotos desde la configuración del widget (pestaña Fotos).";
                        return root.errorMessage || "Ha ocurrido un error inesperado.";
                    }
                }

                Text {
                    visible: root.viewState === "error" && root.backendUnreachable
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    color: "#c2c7d6"
                    font.pixelSize: root.compact ? 9 : 12
                    text: "Si es la primera vez en este PC, ejecuta en una terminal:\ngit clone https://github.com/Pablo3314/kde-photo-frame.git && cd kde-photo-frame && ./install.sh"
                }

                Text {
                    visible: root.viewState === "error" && root.backendUnreachable
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    color: "#9aa2b8"
                    font.family: "monospace"
                    font.pixelSize: root.compact ? 9 : 11
                    text: "systemctl --user start photoframe"
                }

                Row {
                    anchors.horizontalCenter: parent.horizontalCenter
                    spacing: 10
                    visible: root.viewState === "empty" || root.viewState === "error"
                    CardButton {
                        text: root.viewState === "empty" ? "Abrir asistente" : "Reintentar"
                        primary: true
                        onActivated: {
                            if (root.viewState === "empty") root.openSettings();
                            else root.retry();
                        }
                    }
                    CardButton {
                        text: root.viewState === "empty" ? "Reintentar" : "Abrir asistente"
                        onActivated: {
                            if (root.viewState === "empty") root.retry();
                            else root.openSettings();
                        }
                    }
                }
            }
        }
    }
}

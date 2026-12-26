// Utilidades compartidas por las páginas de configuración del widget.
// Hablan con el servicio local del Marco de Fotos (mismas rutas /api/...).
.pragma library

var DEFAULT_URL = "http://127.0.0.1:8765";

// Estados del trabajo de Picker en los que sigue habiendo actividad.
var JOB_ACTIVE = {
    starting: true,
    awaiting_oauth: true,
    authorizing: true,
    creating: true,
    awaiting_pick: true,
    importing: true
};

function normalizeUrl(value) {
    var u = String(value === undefined || value === null ? "" : value).trim();
    if (u === "") return DEFAULT_URL;
    if (!/^https?:\/\//i.test(u)) u = "http://" + u;
    return u.replace(/\/+$/, "");
}

function request(baseUrl, method, path, body, callback, timeoutMs) {
    var xhr = new XMLHttpRequest();
    var finished = false;
    var done = false;

    function finish(ok, status, data, detail) {
        if (done) return;
        done = true;
        callback(ok, status, data, detail || "");
    }

    try {
        xhr.open(method, normalizeUrl(baseUrl) + path);
    } catch (e) {
        finish(false, 0, null, "La dirección del servicio no es válida.");
        return;
    }
    if (body !== null && body !== undefined) {
        xhr.setRequestHeader("Content-Type", "application/json");
    }
    xhr.timeout = timeoutMs || 15000;
    xhr.onreadystatechange = function() {
        if (xhr.readyState !== XMLHttpRequest.DONE || finished) return;
        finished = true;
        var data = null;
        try { data = JSON.parse(xhr.responseText); } catch (e) { data = null; }
        if (xhr.status >= 200 && xhr.status < 300) {
            finish(true, xhr.status, data, "");
        } else if (xhr.status === 0) {
            finish(false, 0, null, "Sin conexión con el servicio local.");
        } else {
            finish(false, xhr.status, data,
                   (data && data.error) ? String(data.error) : ("El servicio respondió HTTP " + xhr.status + "."));
        }
    };
    xhr.ontimeout = function() {
        if (finished) return;
        finished = true;
        finish(false, 0, null, "El servicio local tardó demasiado en responder.");
    };
    xhr.onerror = function() {
        if (finished) return;
        finished = true;
        finish(false, 0, null, "Sin conexión con el servicio local.");
    };
    try {
        xhr.send(body === null || body === undefined ? null : JSON.stringify(body));
    } catch (e) {
        finish(false, 0, null, "Sin conexión con el servicio local.");
    }
}

function get(baseUrl, path, callback) {
    request(baseUrl, "GET", path, null, callback, 12000);
}

function post(baseUrl, path, body, callback, timeoutMs) {
    request(baseUrl, "POST", path, body === undefined || body === null ? {} : body, callback, timeoutMs || 25000);
}

function patch(baseUrl, path, body, callback) {
    request(baseUrl, "PATCH", path, body, callback, 12000);
}

function del(baseUrl, path, callback) {
    request(baseUrl, "DELETE", path, null, callback, 15000);
}

function jobActive(state) {
    return JOB_ACTIVE[state] === true;
}

function pad2(n) {
    return (n < 10 ? "0" : "") + n;
}

// Convierte una marca de tiempo Unix (segundos) en un texto corto legible.
function formatWhen(seconds) {
    if (!seconds) return "nunca";
    var d = new Date(Number(seconds) * 1000);
    if (isNaN(d.getTime())) return "nunca";
    var now = new Date();
    var time = pad2(d.getHours()) + ":" + pad2(d.getMinutes());
    var sameDay = d.getFullYear() === now.getFullYear()
        && d.getMonth() === now.getMonth()
        && d.getDate() === now.getDate();
    if (sameDay) return "hoy a las " + time;
    return pad2(d.getDate()) + "/" + pad2(d.getMonth() + 1) + "/" + d.getFullYear() + " a las " + time;
}

// Devuelve null si el texto está vacío, NaN si no es un número, o el número.
function parseCoordinate(text) {
    var s = String(text === undefined || text === null ? "" : text).trim().replace(",", ".");
    if (s === "") return null;
    var n = Number(s);
    if (!isFinite(n)) return NaN;
    return n;
}

function formatNumber(n) {
    var value = Number(n) || 0;
    try {
        return value.toLocaleString(Qt.locale(), "f", 0);
    } catch (e) {
        return String(value);
    }
}

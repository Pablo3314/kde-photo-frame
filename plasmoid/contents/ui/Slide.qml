// Una diapositiva del marco: foto nítida + fondo desenfocado opcional + Ken Burns.
// Se usa desde FrameView.qml (dos instancias que se funden en cruz).
import QtQuick
import QtQuick.Effects

Item {
    id: slide

    property url imageSource: ""
    property int fitMode: 0              // 0 = rellenar (cover), 1 = completa con fondo desenfocado
    property bool kenBurnsActive: false
    property bool kenBurnsForward: true
    property int kenBurnsDuration: 20000
    property bool motionPaused: false
    property bool ready: false

    signal imageReady()
    signal imageFailed()

    clip: true

    function prepare() {
        kenAnim.stop();
        kenWrapper.scale = 1.0;
        kenTranslate.x = 0;
        kenTranslate.y = 0;
        ready = false;
    }

    function startMotion() {
        if (!ready || !kenBurnsActive || kenBurnsDuration <= 0) return;
        var px = Math.min(18, Math.max(4, slide.width * 0.012));
        var py = Math.min(10, Math.max(3, slide.height * 0.008));
        // Escala mínima para que al desplazar la foto nunca se vean bordes negros.
        var minScale = Math.max(
            1.04,
            1.0 + (2 * px) / Math.max(1, slide.width) + 0.015,
            1.0 + (2 * py) / Math.max(1, slide.height) + 0.015
        );
        kenZoom.from = minScale;
        kenZoom.to = minScale + 0.075;
        kenMoveX.from = kenBurnsForward ? -px : px;
        kenMoveX.to = kenBurnsForward ? px : -px;
        kenMoveY.from = kenBurnsForward ? py : -py;
        kenMoveY.to = kenBurnsForward ? -py : py;
        kenWrapper.scale = kenZoom.from;
        kenTranslate.x = kenMoveX.from;
        kenTranslate.y = kenMoveY.from;
        kenAnim.restart();
        if (motionPaused) kenAnim.pause();
    }

    function fadeTo(value, ms) {
        if (ms <= 0) {
            fadeAnim.stop();
            slide.opacity = value;
            return;
        }
        fadeAnim.stop();
        fadeAnim.from = slide.opacity;
        fadeAnim.to = value;
        fadeAnim.duration = ms;
        fadeAnim.start();
    }

    onKenBurnsActiveChanged: {
        if (kenBurnsActive) {
            if (ready) startMotion();
        } else {
            kenAnim.stop();
            kenWrapper.scale = 1.0;
            kenTranslate.x = 0;
            kenTranslate.y = 0;
        }
    }

    onMotionPausedChanged: {
        if (!kenBurnsActive || !ready) return;
        if (motionPaused) {
            if (kenAnim.running) kenAnim.pause();
        } else if (kenAnim.paused) {
            kenAnim.resume();
        } else if (kenWrapper.scale === 1.0) {
            startMotion();
        }
    }

    onImageSourceChanged: {
        if (imageSource === "") {
            kenAnim.stop();
            ready = false;
            kenWrapper.scale = 1.0;
            kenTranslate.x = 0;
            kenTranslate.y = 0;
        }
    }

    // ---------------------------------------------------- fondo desenfocado
    Image {
        id: blurImage
        anchors.fill: parent
        anchors.margins: -Math.max(28, Math.round(Math.min(slide.width, slide.height) * 0.07))
        source: slide.imageSource
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        cache: false
        smooth: true
        sourceSize.width: 480
        visible: false
    }
    MultiEffect {
        anchors.fill: parent
        source: blurImage
        visible: slide.fitMode === 1 && slide.ready
        blurEnabled: true
        blur: 1.0
        blurMax: 96
        saturation: -0.12
        brightness: -0.22
        autoPaddingEnabled: false
    }

    // ------------------------------------------------------------- foto nítida
    Item {
        id: kenWrapper
        anchors.centerIn: parent
        width: slide.width
        height: slide.height
        scale: 1.0
        transform: Translate { id: kenTranslate; x: 0; y: 0 }

        Image {
            id: sharpImage
            anchors.fill: parent
            source: slide.imageSource
            fillMode: slide.fitMode === 1 ? Image.PreserveAspectFit : Image.PreserveAspectCrop
            asynchronous: true
            cache: false
            smooth: true
            mipmap: true
            onStatusChanged: {
                if (status === Image.Ready) {
                    slide.ready = true;
                    slide.startMotion();
                    slide.imageReady();
                } else if (status === Image.Error) {
                    slide.ready = false;
                    slide.imageFailed();
                }
            }
        }
    }

    ParallelAnimation {
        id: kenAnim
        NumberAnimation { id: kenZoom; target: kenWrapper; property: "scale"; from: 1.0; to: 1.085; duration: slide.kenBurnsDuration; easing.type: Easing.InOutSine }
        NumberAnimation { id: kenMoveX; target: kenTranslate; property: "x"; from: 0; to: 0; duration: slide.kenBurnsDuration; easing.type: Easing.InOutSine }
        NumberAnimation { id: kenMoveY; target: kenTranslate; property: "y"; from: 0; to: 0; duration: slide.kenBurnsDuration; easing.type: Easing.InOutSine }
    }

    NumberAnimation { id: fadeAnim; target: slide; property: "opacity"; from: 0; to: 1; duration: 1000; easing.type: Easing.InOutQuad }
}

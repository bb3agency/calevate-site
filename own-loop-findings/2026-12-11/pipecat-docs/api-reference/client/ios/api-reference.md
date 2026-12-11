<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>RTVI Documentation</title>
    <link rel="stylesheet" href="index.css">
</head>
<body>

<div id="sidebar" class="collapsed">
    <div class="toggle-btn" onclick="toggleSidebar()">☰</div>
    <div class="framework-list">
        <ul>
            <li onclick="loadFramework('PipecatClientIOS')">PipecatClientIOS</li>
            <li onclick="loadFramework('PipecatClientIOSDaily')">PipecatClientIOSDaily</li>
            <li onclick="loadFramework('PipecatClientIOSGeminiLiveWebSocket')">PipecatClientIOSGeminiLiveWebSocket</li>
            <li onclick="loadFramework('PipecatClientIOSOpenAIRealtimeWebrtc')">PipecatClientIOSOpenAIRealtimeWebrtc</li>
            <li onclick="loadFramework('PipecatClientIOSSmallWebrtc')">PipecatClientIOSSmallWebrtc</li>
        </ul>
    </div>
</div>

<div id="main">
    <iframe id="content" src="/PipecatClientIOS/documentation/pipecatclientios"></iframe>
</div>

<script>
    function toggleSidebar() {
        document.getElementById('sidebar').classList.toggle('collapsed');
    }

    function loadFramework(framework) {
        document.getElementById('content').src = `${framework}/documentation/${framework.toLowerCase()}`;
    }
</script>

</body>
</html>

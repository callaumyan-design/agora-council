package agoracouncil

import "embed"

// EmbeddedStatic holds the complete Web Studio frontend (static/index.html, css, js).
//
//go:embed static
var EmbeddedStatic embed.FS

// EmbeddedBridgeScript holds the zero-dependency Python local bridge script.
//
//go:embed bridge/agora_local_bridge.py
var EmbeddedBridgeScript string

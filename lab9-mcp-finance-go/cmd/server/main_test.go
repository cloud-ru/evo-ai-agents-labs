package main

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/cloud-ru/mcp-finance-go/internal/config"
	"go.opentelemetry.io/otel"
)

func newTestServer(t *testing.T) *httptest.Server {
	t.Helper()
	cfg, err := config.LoadConfig()
	if err != nil {
		t.Fatalf("LoadConfig failed: %v", err)
	}
	return httptest.NewServer(buildRouter(cfg, otel.Tracer("test-mcp-finance")))
}

func TestHealthAndMCPProtocolLifecycle(t *testing.T) {
	ts := newTestServer(t)
	defer ts.Close()

	// 1. Health check
	healthResp, err := http.Get(ts.URL + "/health/ready")
	if err != nil {
		t.Fatalf("GET /health/ready failed: %v", err)
	}
	defer healthResp.Body.Close()
	if healthResp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 on /health/ready, got %d", healthResp.StatusCode)
	}

	// 2. GET /mcp returns 405 per Streamable HTTP stateless spec
	getMCP, err := http.Get(ts.URL + "/mcp")
	if err != nil {
		t.Fatalf("GET /mcp failed: %v", err)
	}
	getMCP.Body.Close()
	if getMCP.StatusCode != http.StatusMethodNotAllowed {
		t.Fatalf("expected 405 on GET /mcp, got %d", getMCP.StatusCode)
	}

	// 3. initialize
	initBody := `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"test","version":"1.0"}}}`
	initResp, err := http.Post(ts.URL+"/mcp", "application/json", strings.NewReader(initBody))
	if err != nil {
		t.Fatalf("initialize POST failed: %v", err)
	}
	defer initResp.Body.Close()
	if initResp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 on initialize, got %d", initResp.StatusCode)
	}
	if initResp.Header.Get("Mcp-Session-Id") == "" {
		t.Fatalf("expected Mcp-Session-Id header on initialize")
	}

	// 4. notifications/initialized -> 202 Accepted
	notifBody := `{"jsonrpc":"2.0","method":"notifications/initialized"}`
	notifResp, err := http.Post(ts.URL+"/mcp", "application/json", strings.NewReader(notifBody))
	if err != nil {
		t.Fatalf("notification POST failed: %v", err)
	}
	notifResp.Body.Close()
	if notifResp.StatusCode != http.StatusAccepted {
		t.Fatalf("expected 202 on notification, got %d", notifResp.StatusCode)
	}

	// 5. tools/list -> 5 tools
	listBody := `{"jsonrpc":"2.0","id":2,"method":"tools/list"}`
	listResp, err := http.Post(ts.URL+"/mcp", "application/json", strings.NewReader(listBody))
	if err != nil {
		t.Fatalf("tools/list POST failed: %v", err)
	}
	defer listResp.Body.Close()
	var listParsed struct {
		Result struct {
			Tools []mcpToolDefinition `json:"tools"`
		} `json:"result"`
	}
	if err := json.NewDecoder(listResp.Body).Decode(&listParsed); err != nil {
		t.Fatalf("decode tools/list failed: %v", err)
	}
	if len(listParsed.Result.Tools) != 5 {
		t.Fatalf("expected 5 tools, got %d", len(listParsed.Result.Tools))
	}

	// 6. tools/call -> loan_schedule_annuity (88848.79)
	callPayload := map[string]interface{}{
		"jsonrpc": "2.0",
		"id":      3,
		"method":  "tools/call",
		"params": map[string]interface{}{
			"name": "loan_schedule_annuity",
			"arguments": map[string]interface{}{
				"principal":           1000000,
				"annual_rate_percent": 12,
				"months":              12,
			},
		},
	}
	rawCall, _ := json.Marshal(callPayload)
	callResp, err := http.Post(ts.URL+"/mcp", "application/json", bytes.NewReader(rawCall))
	if err != nil {
		t.Fatalf("tools/call POST failed: %v", err)
	}
	defer callResp.Body.Close()
	var callParsed struct {
		Result struct {
			IsError bool `json:"isError"`
			Content []struct {
				Text string `json:"text"`
			} `json:"content"`
		} `json:"result"`
	}
	if err := json.NewDecoder(callResp.Body).Decode(&callParsed); err != nil {
		t.Fatalf("decode tools/call failed: %v", err)
	}
	if callParsed.Result.IsError || len(callParsed.Result.Content) == 0 {
		t.Fatalf("unexpected tools/call error: %+v", callParsed)
	}
	if !strings.Contains(callParsed.Result.Content[0].Text, "88848.79") {
		t.Fatalf("expected 88848.79 in output, got: %s", callParsed.Result.Content[0].Text)
	}
}

package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"github.com/cloud-ru/mcp-finance-go/internal/config"
	"github.com/cloud-ru/mcp-finance-go/internal/tools"
	"github.com/cloud-ru/mcp-finance-go/internal/tracing"
	"github.com/prometheus/client_golang/prometheus/promhttp"
	"go.opentelemetry.io/otel/trace"
)

const (
	defaultProtocolVersion = "2025-06-18"
	maxRequestBodyBytes    = 4 << 20 // 4 MiB
)

var supportedProtocolVersions = map[string]bool{
	"2025-06-18": true,
	"2025-03-26": true,
	"2024-11-05": true,
}

type jsonRPCRequest struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id,omitempty"`
	Method  string          `json:"method"`
	Params  json.RawMessage `json:"params,omitempty"`
}

type jsonRPCError struct {
	Code    int         `json:"code"`
	Message string      `json:"message"`
	Data    interface{} `json:"data,omitempty"`
}

type jsonRPCResponse struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id"`
	Result  interface{}     `json:"result,omitempty"`
	Error   *jsonRPCError   `json:"error,omitempty"`
}

type mcpToolDefinition struct {
	Name        string                 `json:"name"`
	Description string                 `json:"description"`
	InputSchema map[string]interface{} `json:"inputSchema"`
}

type mcpServer struct {
	cfg      *config.Config
	tracer   trace.Tracer
	handlers map[string]tools.ToolHandler
	toolDefs []mcpToolDefinition
}

func newMCPServer(cfg *config.Config, tracer trace.Tracer) *mcpServer {
	handlers := map[string]tools.ToolHandler{
		"loan_schedule_annuity":      tools.LoanScheduleAnnuityHandler(cfg, tracer),
		"loan_schedule_differential": tools.LoanScheduleDifferentialHandler(cfg, tracer),
		"deposit_schedule_compound":  tools.DepositScheduleCompoundHandler(cfg, tracer),
		"compare_loan_schedules":     tools.CompareLoanSchedulesHandler(cfg, tracer),
		"investment_calculator":      tools.InvestmentCalculatorHandler(cfg, tracer),
	}

	loanParams := map[string]interface{}{
		"type": "object",
		"properties": map[string]interface{}{
			"principal": map[string]interface{}{
				"type":        "number",
				"description": "Сумма кредита (> 0)",
			},
			"annual_rate_percent": map[string]interface{}{
				"type":        "number",
				"description": "Годовая процентная ставка (например, 12 для 12%)",
			},
			"months": map[string]interface{}{
				"type":        "integer",
				"description": "Срок кредита в месяцах",
			},
		},
		"required": []string{"principal", "annual_rate_percent", "months"},
	}

	depositParams := map[string]interface{}{
		"type": "object",
		"properties": map[string]interface{}{
			"initial_amount": map[string]interface{}{
				"type":        "number",
				"description": "Начальная сумма (>= 0)",
			},
			"annual_rate_percent": map[string]interface{}{
				"type":        "number",
				"description": "Годовая ставка/доходность в процентах",
			},
			"months": map[string]interface{}{
				"type":        "integer",
				"description": "Срок в месяцах",
			},
			"monthly_contribution": map[string]interface{}{
				"type":        "number",
				"description": "Ежемесячный взнос (>= 0)",
			},
			"contribution_at_beginning": map[string]interface{}{
				"type":        "boolean",
				"description": "true — взнос в начале месяца, false — в конце месяца",
			},
		},
		"required": []string{
			"initial_amount",
			"annual_rate_percent",
			"months",
			"monthly_contribution",
			"contribution_at_beginning",
		},
	}

	toolDefs := []mcpToolDefinition{
		{
			Name:        "loan_schedule_annuity",
			Description: "Аннуитетный кредит: расчёт фиксированного ежемесячного платежа и помесячного графика выплат.",
			InputSchema: loanParams,
		},
		{
			Name:        "loan_schedule_differential",
			Description: "Дифференцированный кредит: расчёт помесячного графика с постоянной частью тела долга и убывающими процентами.",
			InputSchema: loanParams,
		},
		{
			Name:        "deposit_schedule_compound",
			Description: "Вклад с ежемесячной капитализацией процентов и регулярными пополнениями.",
			InputSchema: depositParams,
		},
		{
			Name:        "compare_loan_schedules",
			Description: "Сравнение аннуитетного и дифференцированного кредитов с одинаковыми параметрами.",
			InputSchema: loanParams,
		},
		{
			Name:        "investment_calculator",
			Description: "Калькулятор инвестиций с регулярными взносами, сложным процентом и метриками ROI.",
			InputSchema: depositParams,
		},
	}

	return &mcpServer{
		cfg:      cfg,
		tracer:   tracer,
		handlers: handlers,
		toolDefs: toolDefs,
	}
}

func generateSessionID() string {
	buf := make([]byte, 16)
	if _, err := rand.Read(buf); err != nil {
		return fmt.Sprintf("sess-%d", time.Now().UnixNano())
	}
	return hex.EncodeToString(buf)
}

func isNotification(id json.RawMessage) bool {
	trimmed := strings.TrimSpace(string(id))
	return trimmed == ""
}

func normalizeToolArguments(args map[string]interface{}) map[string]interface{} {
	if args == nil {
		return map[string]interface{}{}
	}
	if _, hasRatePct := args["annual_rate_percent"]; !hasRatePct {
		if aliasRate, ok := args["annual_rate"]; ok {
			copied := make(map[string]interface{}, len(args)+1)
			for k, v := range args {
				copied[k] = v
			}
			copied["annual_rate_percent"] = aliasRate
			return copied
		}
	}
	return args
}

func (s *mcpServer) handleSingleRPC(ctx context.Context, req jsonRPCRequest) (*jsonRPCResponse, string) {
	if isNotification(req.ID) {
		return nil, ""
	}

	if req.JSONRPC != "2.0" || strings.TrimSpace(req.Method) == "" {
		return &jsonRPCResponse{
			JSONRPC: "2.0",
			ID:      req.ID,
			Error:   &jsonRPCError{Code: -32600, Message: "Invalid Request"},
		}, ""
	}

	switch req.Method {
	case "initialize":
		var initParams struct {
			ProtocolVersion string `json:"protocolVersion"`
		}
		_ = json.Unmarshal(req.Params, &initParams)
		negotiated := defaultProtocolVersion
		if supportedProtocolVersions[initParams.ProtocolVersion] {
			negotiated = initParams.ProtocolVersion
		}
		sessionID := generateSessionID()
		return &jsonRPCResponse{
			JSONRPC: "2.0",
			ID:      req.ID,
			Result: map[string]interface{}{
				"protocolVersion": negotiated,
				"capabilities": map[string]interface{}{
					"tools": map[string]interface{}{
						"listChanged": false,
					},
				},
				"serverInfo": map[string]interface{}{
					"name":    "mcp-finance-server",
					"version": "1.0.0",
				},
			},
		}, sessionID

	case "ping":
		return &jsonRPCResponse{
			JSONRPC: "2.0",
			ID:      req.ID,
			Result:  map[string]interface{}{},
		}, ""

	case "tools/list":
		return &jsonRPCResponse{
			JSONRPC: "2.0",
			ID:      req.ID,
			Result: map[string]interface{}{
				"tools": s.toolDefs,
			},
		}, ""

	case "tools/call":
		var callParams struct {
			Name      string                 `json:"name"`
			Arguments map[string]interface{} `json:"arguments"`
		}
		if err := json.Unmarshal(req.Params, &callParams); err != nil || strings.TrimSpace(callParams.Name) == "" {
			return &jsonRPCResponse{
				JSONRPC: "2.0",
				ID:      req.ID,
				Error:   &jsonRPCError{Code: -32602, Message: "Invalid tool call parameters"},
			}, ""
		}

		handler, exists := s.handlers[callParams.Name]
		if !exists {
			return &jsonRPCResponse{
				JSONRPC: "2.0",
				ID:      req.ID,
				Error:   &jsonRPCError{Code: -32602, Message: fmt.Sprintf("Unknown tool: %s", callParams.Name)},
			}, ""
		}

		result, err := handler(ctx, normalizeToolArguments(callParams.Arguments))
		if err != nil {
			return &jsonRPCResponse{
				JSONRPC: "2.0",
				ID:      req.ID,
				Result: map[string]interface{}{
					"content": []map[string]interface{}{
						{"type": "text", "text": err.Error()},
					},
					"isError": true,
				},
			}, ""
		}

		formatted, marshalErr := json.Marshal(result)
		if marshalErr != nil {
			return &jsonRPCResponse{
				JSONRPC: "2.0",
				ID:      req.ID,
				Error:   &jsonRPCError{Code: -32603, Message: "Failed to serialize tool result"},
			}, ""
		}

		return &jsonRPCResponse{
			JSONRPC: "2.0",
			ID:      req.ID,
			Result: map[string]interface{}{
				"content": []map[string]interface{}{
					{"type": "text", "text": string(formatted)},
				},
				"structuredContent": result,
				"isError":           false,
			},
		}, ""

	default:
		// Прямой JSON-RPC вызов по имени инструмента (обратная совместимость с примером из README)
		if handler, exists := s.handlers[req.Method]; exists {
			var directArgs map[string]interface{}
			if len(req.Params) > 0 {
				if err := json.Unmarshal(req.Params, &directArgs); err != nil {
					return &jsonRPCResponse{
						JSONRPC: "2.0",
						ID:      req.ID,
						Error:   &jsonRPCError{Code: -32602, Message: "Invalid parameters"},
					}, ""
				}
			}
			result, err := handler(ctx, normalizeToolArguments(directArgs))
			if err != nil {
				return &jsonRPCResponse{
					JSONRPC: "2.0",
					ID:      req.ID,
					Error:   &jsonRPCError{Code: -32602, Message: err.Error()},
				}, ""
			}
			return &jsonRPCResponse{
				JSONRPC: "2.0",
				ID:      req.ID,
				Result:  result,
			}, ""
		}

		return &jsonRPCResponse{
			JSONRPC: "2.0",
			ID:      req.ID,
			Error:   &jsonRPCError{Code: -32601, Message: fmt.Sprintf("Method not found: %s", req.Method)},
		}, ""
	}
}

func (s *mcpServer) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	switch r.Method {
	case http.MethodGet:
		// По спецификации MCP Streamable HTTP: сервер без push-потока возвращает 405 на GET /mcp
		w.Header().Set("Allow", "POST, DELETE")
		http.Error(w, "Standalone SSE stream is not enabled on this stateless MCP endpoint", http.StatusMethodNotAllowed)
		return

	case http.MethodDelete:
		w.WriteHeader(http.StatusNoContent)
		return

	case http.MethodPost:
		defer r.Body.Close()
		body, err := io.ReadAll(io.LimitReader(r.Body, maxRequestBodyBytes))
		if err != nil {
			http.Error(w, "Failed to read request body", http.StatusBadRequest)
			return
		}

		trimmed := strings.TrimSpace(string(body))
		if trimmed == "" {
			writeJSON(w, http.StatusBadRequest, jsonRPCResponse{
				JSONRPC: "2.0",
				ID:      json.RawMessage("null"),
				Error:   &jsonRPCError{Code: -32700, Message: "Empty JSON-RPC body"},
			})
			return
		}

		if strings.HasPrefix(trimmed, "[") {
			var batch []jsonRPCRequest
			if err := json.Unmarshal(body, &batch); err != nil || len(batch) == 0 {
				writeJSON(w, http.StatusOK, jsonRPCResponse{
					JSONRPC: "2.0",
					ID:      json.RawMessage("null"),
					Error:   &jsonRPCError{Code: -32700, Message: "Parse error"},
				})
				return
			}
			responses := make([]*jsonRPCResponse, 0, len(batch))
			var sessionID string
			for _, req := range batch {
				resp, sid := s.handleSingleRPC(r.Context(), req)
				if sid != "" {
					sessionID = sid
				}
				if resp != nil {
					responses = append(responses, resp)
				}
			}
			if sessionID != "" {
				w.Header().Set("Mcp-Session-Id", sessionID)
			}
			if len(responses) == 0 {
				w.WriteHeader(http.StatusAccepted)
				return
			}
			writeJSON(w, http.StatusOK, responses)
			return
		}

		var single jsonRPCRequest
		if err := json.Unmarshal(body, &single); err != nil {
			writeJSON(w, http.StatusOK, jsonRPCResponse{
				JSONRPC: "2.0",
				ID:      json.RawMessage("null"),
				Error:   &jsonRPCError{Code: -32700, Message: "Parse error"},
			})
			return
		}

		resp, sessionID := s.handleSingleRPC(r.Context(), single)
		if sessionID != "" {
			w.Header().Set("Mcp-Session-Id", sessionID)
		}
		if resp == nil {
			w.WriteHeader(http.StatusAccepted)
			return
		}
		writeJSON(w, http.StatusOK, resp)

	default:
		w.Header().Set("Allow", "POST, GET, DELETE")
		http.Error(w, "Method Not Allowed", http.StatusMethodNotAllowed)
	}
}

func writeJSON(w http.ResponseWriter, statusCode int, payload interface{}) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(statusCode)
	_ = json.NewEncoder(w).Encode(payload)
}

func buildRouter(cfg *config.Config, tracer trace.Tracer) http.Handler {
	mux := http.NewServeMux()
	mcpHandler := newMCPServer(cfg, tracer)

	healthHandler := func(w http.ResponseWriter, _ *http.Request) {
		writeJSON(w, http.StatusOK, map[string]string{
			"status":  "ok",
			"service": cfg.OTELServiceName,
		})
	}

	mux.Handle("/mcp", mcpHandler)
	mux.Handle("/mcp/", mcpHandler)
	mux.HandleFunc("/health", healthHandler)
	mux.HandleFunc("/health/live", healthHandler)
	mux.HandleFunc("/health/ready", healthHandler)
	mux.Handle("/metrics", promhttp.Handler())
	return mux
}

func main() {
	cfg, err := config.LoadConfig()
	if err != nil {
		log.Fatalf("Failed to load config: %v", err)
	}

	if err := tracing.InitTracing(cfg.OTELServiceName); err != nil {
		log.Fatalf("Failed to initialize OpenTelemetry: %v", err)
	}

	addr := fmt.Sprintf("0.0.0.0:%d", cfg.Port)
	srv := &http.Server{
		Addr:              addr,
		Handler:           buildRouter(cfg, tracing.Tracer),
		ReadHeaderTimeout: 10 * time.Second,
		ReadTimeout:       30 * time.Second,
		WriteTimeout:      60 * time.Second,
		IdleTimeout:       120 * time.Second,
	}

	errCh := make(chan error, 1)
	go func() {
		log.Printf("Starting Go MCP Finance Server on http://%s/mcp", addr)
		if serveErr := srv.ListenAndServe(); serveErr != nil && !errors.Is(serveErr, http.ErrServerClosed) {
			errCh <- serveErr
		}
	}()

	sigCh := make(chan os.Signal, 1)
	signal.Notify(sigCh, syscall.SIGINT, syscall.SIGTERM)

	select {
	case sig := <-sigCh:
		log.Printf("Received signal %s, shutting down gracefully...", sig)
	case serveErr := <-errCh:
		log.Fatalf("HTTP server failed: %v", serveErr)
	}

	shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := srv.Shutdown(shutdownCtx); err != nil {
		log.Printf("Graceful shutdown error: %v", err)
	}
}

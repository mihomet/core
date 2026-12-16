// Copied only into infra/conf in the pinned Xray archive. Keep Xray's module
// graph separate from Mihomo; these imports never enter the production patch.
package conf

import (
	"context"
	"encoding/json"
	"github.com/xtls/xray-core/app/proxyman"
	proxyoutbound "github.com/xtls/xray-core/app/proxyman/outbound"
	outboundfeature "github.com/xtls/xray-core/features/outbound"
	"os"
	"reflect"
	"testing"
	"time"

	"github.com/xtls/xray-core/app/observatory"
	"github.com/xtls/xray-core/app/observatory/burst"
	"github.com/xtls/xray-core/app/router"
	"github.com/xtls/xray-core/infra/conf/cfgcommon/duration"
)

type mihometLeastLoadStats struct {
	All         int64 `json:"all"`
	Fail        int64 `json:"fail"`
	AverageNS   int64 `json:"averageNs"`
	DeviationNS int64 `json:"deviationNs"`
}

type mihometLeastLoadObservation struct {
	Tag         string                 `json:"tag"`
	Alive       bool                   `json:"alive"`
	DelayMillis int64                  `json:"delayMillis"`
	Stats       *mihometLeastLoadStats `json:"stats"`
	SamplesNS   []int64                `json:"samplesNs"`
}

type mihometLeastLoadConfig struct {
	Costs       []*router.StrategyWeight `json:"costs"`
	BaselinesNS []int64                  `json:"baselinesNs"`
	Expected    int32                    `json:"expected"`
	MaxRTTNS    int64                    `json:"maxRTTNs"`
	Tolerance   float64                  `json:"tolerance"`
}

func (v mihometLeastLoadConfig) build(t *testing.T) *router.StrategyLeastLoadConfig {
	t.Helper()
	config := strategyLeastLoadConfig{
		Costs: v.Costs, Expected: v.Expected, MaxRTT: duration.Duration(v.MaxRTTNS), Tolerance: v.Tolerance,
	}
	for _, baseline := range v.BaselinesNS {
		config.Baselines = append(config.Baselines, duration.Duration(baseline))
	}
	message, err := config.Build() // Exercise Xray's real float32 conversion and normalization.
	if err != nil {
		t.Fatal(err)
	}
	return message.(*router.StrategyLeastLoadConfig)
}

func (v mihometLeastLoadObservation) status(t *testing.T) *observatory.OutboundStatus {
	t.Helper()
	status := &observatory.OutboundStatus{OutboundTag: v.Tag, Alive: v.Alive, Delay: v.DelayMillis}
	if v.Stats != nil {
		status.HealthPing = &observatory.HealthPingMeasurementResult{
			All: v.Stats.All, Fail: v.Stats.Fail, Average: v.Stats.AverageNS, Deviation: v.Stats.DeviationNS,
		}
	}
	if len(v.SamplesNS) > 0 {
		result := burst.NewHealthPingResult(len(v.SamplesNS), time.Hour)
		for _, sample := range v.SamplesNS {
			result.Put(time.Duration(sample))
		}
		stats := result.Get()
		actual := &mihometLeastLoadStats{int64(stats.All), int64(stats.Fail), int64(stats.Average), int64(stats.Deviation)}
		if !reflect.DeepEqual(actual, v.Stats) || v.Alive != (stats.All != stats.Fail) || v.DelayMillis != stats.Average.Milliseconds() {
			t.Fatalf("%q snapshot disagrees with Xray burst statistics: got %+v, vector %+v", v.Tag, actual, v)
		}
	}
	return status
}

func TestMihometScopedLeastLoadReference(t *testing.T) {
	file, err := os.Open(os.Getenv("MIHOMET_LEASTLOAD_VECTORS"))
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	var vectors struct {
		XrayCommit     string `json:"xrayCommit"`
		MihomoCommit   string `json:"mihomoCommit"`
		SelectionCases []struct {
			Scope                string `json:"scope"`
			Tags, Prefixes, Want []string
		} `json:"selectionCases"`
		WeightCases []struct {
			Name  string                   `json:"name"`
			Rules []*router.StrategyWeight `json:"rules"`
			Tags  []string                 `json:"tags"`
			Want  []float64                `json:"want"`
		} `json:"weightCases"`
		PoolCases []struct {
			Name         string                        `json:"name"`
			Config       mihometLeastLoadConfig        `json:"config"`
			Candidates   []string                      `json:"candidates"`
			Observations []mihometLeastLoadObservation `json:"observations"`
			Want         []router.MihometLeastLoadNode `json:"want"`
		} `json:"poolCases"`
	}
	decoder := json.NewDecoder(file)
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&vectors); err != nil {
		t.Fatal(err)
	}
	if vectors.XrayCommit != "a4a3dff5b20c2faae567b742c172c7b95e75c083" ||
		vectors.MihomoCommit != "0455d0d28c4526937380505153e65a843d8612e8" {
		t.Fatal("unexpected fixture provenance")
	}
	for _, vector := range vectors.SelectionCases {
		t.Run("scope/"+vector.Scope, func(t *testing.T) {
			manager, err := proxyoutbound.New(context.Background(), &proxyman.OutboundConfig{})
			if err != nil {
				t.Fatal(err)
			}
			for _, tag := range vector.Tags {
				if err := manager.AddHandler(context.Background(), mihometScopedHandler{tag: tag}); err != nil {
					t.Fatal(err)
				}
			}
			if got := manager.Select(vector.Prefixes); !reflect.DeepEqual(got, vector.Want) {
				t.Fatalf("actual pinned HandlerSelector.Select=%q want=%q", got, vector.Want)
			}
			if err := manager.Close(); err != nil {
				t.Fatal(err)
			}
		})
	}
	for _, vector := range vectors.WeightCases {
		t.Run("weights/"+vector.Name, func(t *testing.T) {
			manager := router.NewWeightManager(vector.Rules, 1, func(value, weight float64) float64 { return value * weight })
			if len(vector.Tags) != len(vector.Want) {
				t.Fatal("incomplete cost vector")
			}
			for i, tag := range vector.Tags {
				if got := manager.Get(tag); got != vector.Want[i] {
					t.Errorf("cost(%q) = %.17g, want %.17g", tag, got, vector.Want[i])
				}
			}
		})
	}
	for _, vector := range vectors.PoolCases {
		t.Run("pool/"+vector.Name, func(t *testing.T) {
			var statuses []*observatory.OutboundStatus
			for _, observation := range vector.Observations {
				statuses = append(statuses, observation.status(t))
			}
			actual := router.MihometLeastLoadPool(vector.Config.build(t), vector.Candidates, statuses)
			if len(actual) != len(vector.Want) || (len(actual) > 0 && !reflect.DeepEqual(actual, vector.Want)) {
				t.Fatalf("pool = %+v, want %+v", actual, vector.Want)
			}
		})
	}
}

// Only labels enter the real Manager.Select algorithm; no network or algorithm replacement.
type mihometScopedHandler struct {
	outboundfeature.Handler
	tag string
}

func (h mihometScopedHandler) Tag() string  { return h.tag }
func (h mihometScopedHandler) Start() error { return nil }
func (h mihometScopedHandler) Close() error { return nil }

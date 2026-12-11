// Copied only into an archived Xray tree by test-leastload-model.sh.
// It exposes Xray's existing private selection methods without changing them.
package router

import (
	"context"

	"github.com/xtls/xray-core/app/observatory"
	"github.com/xtls/xray-core/features/extension"
	"google.golang.org/protobuf/proto"
)

type MihometLeastLoadNode struct {
	Tag             string `json:"tag"`
	All             int64  `json:"all"`
	Fail            int64  `json:"fail"`
	AverageNS       int64  `json:"averageNs"`
	DeviationCostNS int64  `json:"deviationCostNs"`
}

type mihometLeastLoadObserver struct{ statuses []*observatory.OutboundStatus }

func (o mihometLeastLoadObserver) GetObservation(context.Context) (proto.Message, error) {
	return &observatory.ObservationResult{Status: o.statuses}, nil
}
func (o mihometLeastLoadObserver) Type() interface{} { return extension.ObservatoryType() }
func (o mihometLeastLoadObserver) Start() error      { return nil }
func (o mihometLeastLoadObserver) Close() error      { return nil }

func MihometLeastLoadPool(settings *StrategyLeastLoadConfig, candidates []string, statuses []*observatory.OutboundStatus) []MihometLeastLoadNode {
	strategy := NewLeastLoadStrategy(settings)
	strategy.ctx = context.Background()
	strategy.observer = mihometLeastLoadObserver{statuses}
	var result []MihometLeastLoadNode
	for _, node := range strategy.pickOutbounds(candidates) {
		result = append(result, MihometLeastLoadNode{
			Tag: node.Tag, All: int64(node.CountAll), Fail: int64(node.CountFail),
			AverageNS: int64(node.RTTAverage), DeviationCostNS: int64(node.RTTDeviationCost),
		})
	}
	return result
}

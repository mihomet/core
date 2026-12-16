// Copied into the pinned Xray archive only; these seams leave the algorithms intact.
package burst

import (
	"context"
	"time"

	"github.com/xtls/xray-core/common/dice"
	"github.com/xtls/xray-core/features/routing"
)

type mihometReferenceTimer interface{ Stop() bool }
type mihometReferenceTicker interface {
	C() <-chan time.Time
	Stop()
}
type mihometReferenceClient interface {
	MeasureDelay(string) (time.Duration, error)
}
type mihometRealTicker struct{ *time.Ticker }

func (t mihometRealTicker) C() <-chan time.Time { return t.Ticker.C }

var mihometReferenceNow = time.Now
var mihometReferenceAfterFunc = func(d time.Duration, fn func()) mihometReferenceTimer { return time.AfterFunc(d, fn) }
var mihometReferenceNewTicker = func(d time.Duration) mihometReferenceTicker { return mihometRealTicker{time.NewTicker(d)} }
var mihometReferenceRoll = dice.RollInt63n
var mihometReferencePing = func(ctx context.Context, dispatcher routing.Dispatcher, destination string, timeout time.Duration, tag string) mihometReferenceClient {
	return newPingClient(ctx, dispatcher, destination, timeout, tag)
}

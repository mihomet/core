// Reference-only bridge: invokes the pinned private constructor and method.
package burst
import (
 "context"
 "time"
 "github.com/xtls/xray-core/features/routing"
)
func MihometBurstHTTP(ctx context.Context, dispatcher routing.Dispatcher, url,method string, timeout time.Duration) (time.Duration,error) {
 return newPingClient(ctx,dispatcher,url,timeout,"opaque#subject").MeasureDelay(method)
}

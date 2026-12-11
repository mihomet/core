// Reference-only bridge: invokes the pinned private method unchanged.
package observatory
import (
 "context"
 "time"
 "github.com/xtls/xray-core/features/routing"
)
func MihometBasicHTTP(ctx context.Context, dispatcher routing.Dispatcher, url string) (time.Duration,error) {
 observer:=&Observer{ctx:ctx,dispatcher:dispatcher,config:&Config{ProbeUrl:url}}
 result:=observer.probe("opaque#subject")
 observer.updateStatusForResult("opaque#subject",&result)
 if !result.Alive {return 0,fmtError(result.LastErrorReason)}
 return time.Duration(result.Delay)*time.Millisecond,nil
}
type fmtError string
func (e fmtError) Error() string{return string(e)}

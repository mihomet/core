// Reference-only scheduling seams; the pinned background algorithm is unchanged.
package observatory
import "time"
var mihometReferenceBasicSleep=time.Sleep
var mihometReferenceBasicProbe=func(observer *Observer,tag string)ProbeResult{return observer.probe(tag)}

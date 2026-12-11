package observatory_test
import (
 "context"
 "fmt"
 "net"
 "time"
 "github.com/xtls/xray-core/app/observatory"
 "github.com/xtls/xray-core/app/observatory/burst"
 "github.com/xtls/xray-core/common/buf"
 xnet "github.com/xtls/xray-core/common/net"
 "github.com/xtls/xray-core/common/session"
 "github.com/xtls/xray-core/core"
 "github.com/xtls/xray-core/features/routing"
 "github.com/xtls/xray-core/transport"
 _ "github.com/xtls/xray-core/transport/internet/tagged/taggedimpl"
)
type contractDispatcher struct{dial contractDialer}
func (*contractDispatcher) Type() interface{} {return routing.DispatcherType()}
func (*contractDispatcher) Start() error{return nil}
func (*contractDispatcher) Close() error{return nil}
func (*contractDispatcher) DispatchLink(context.Context,xnet.Destination,*transport.Link)error{return fmt.Errorf("unused")}
func (d *contractDispatcher) Dispatch(ctx context.Context,dest xnet.Destination)(*transport.Link,error){
 if session.GetForcedOutboundTagFromContext(ctx)!="opaque#subject" || session.ContentFromContext(ctx)==nil || !session.ContentFromContext(ctx).SkipDNSResolve {return nil,fmt.Errorf("lost tagged dispatcher context")}
 c,err:=d.dial(ctx,"tcp",dest.NetAddr()); if err!=nil{return nil,err}
 link:=&contractLink{Conn:c,reader:buf.NewReader(c),writer:buf.NewWriter(c)}
 return &transport.Link{Reader:link,Writer:link},nil
}
type contractLink struct{net.Conn;reader buf.Reader;writer buf.Writer}
func (c *contractLink) ReadMultiBuffer()(buf.MultiBuffer,error){return c.reader.ReadMultiBuffer()}
func (c *contractLink) WriteMultiBuffer(b buf.MultiBuffer)error{return c.writer.WriteMultiBuffer(b)}
func (c *contractLink) Interrupt(){_ = c.Conn.Close()}
func init(){
 contractProbe=func(ctx context.Context,mode,method,url string,timeout time.Duration,dial contractDialer)(time.Duration,error){
  ctx=context.WithValue(ctx,core.XrayKey(1),new(core.Instance))
  dispatcher:=&contractDispatcher{dial:dial}
  if mode=="xray-basic" {return observatory.MihometBasicHTTP(ctx,dispatcher,url)}
  return burst.MihometBurstHTTP(ctx,dispatcher,url,method,timeout)
 }
}

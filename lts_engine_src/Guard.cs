using System;
using System.Diagnostics;
using System.Management;
using System.Threading;
class Guard {
 static int Busy(){
  Mutex m;
  if(Mutex.TryOpenExisting(@"Local\YassnoOverlayMain",out m)){m.Dispose();return 7;}
  var list=Process.GetProcesses();
  try{
   if(list.Length<5)return 2;
   foreach(var p in list){
    string n;
    try{n=p.ProcessName.ToLowerInvariant();}catch(InvalidOperationException){continue;}
    if(n=="rfactor2"||n=="rfactor2 dedicated")return 8;
    if(n=="yassno-overlay"||n=="yassnooverlay")return 7;
    if(n=="le mans ultimate"||n=="iracingsim64dx11")return 9;
   }
  }finally{foreach(var p in list)p.Dispose();}
  return 0;
 }

 static int Temperature(int limit){
  if(limit==0)return 0;
  double max=0;
  foreach(string provider in new[]{"LibreHardwareMonitor","OpenHardwareMonitor"}){
   try{
    using(var query=new ManagementObjectSearcher(@"root\"+provider,"SELECT Name, Identifier, Value FROM Sensor WHERE SensorType='Temperature'")){
     query.Options.Timeout=TimeSpan.FromSeconds(2);
     using(var sensors=query.Get()){
      foreach(ManagementObject sensor in sensors){
       var id=Convert.ToString(sensor["Identifier"]).ToLowerInvariant();
       if(!id.Contains("cpu"))continue;
       double value=Convert.ToDouble(sensor["Value"]);
       if(value>0&&value<150)max=Math.Max(max,value);
      }
     }
    }
   }catch{}
  }
  if(max==0)return 5;
  if(max>=limit)return 6;
  return 0;
 }
 static int Main(string[] args){
  try{
   int busy=Busy();if(busy!=0)return busy;
   if(args.Length==0)return 0;
   bool owner;using(var gate=new Mutex(true,@"Local\YassnoLTSWorker",out owner)){
   if(!owner)return 4;
   int limit=args.Length>1?int.Parse(args[1]):0;
   int t=Temperature(limit);if(t!=0)return t;
   busy=Busy();if(busy!=0)return busy;
   Console.WriteLine("ready");
   int blocks=0;
   if(limit>0){
    var monitor=new Thread(delegate(){
     while(true){Thread.Sleep(4000);int status=Temperature(limit);if(status!=0)Environment.Exit(status);Interlocked.Exchange(ref blocks,0);}
    });
    monitor.IsBackground=true;monitor.Start();
   }
   using(var parent=Process.GetProcessById(int.Parse(args[0]))){
    while(!parent.WaitForExit(350)){
     busy=Busy();if(busy!=0)return busy;
     if(limit>0&&Interlocked.Increment(ref blocks)>36)return 5;
    }
   }
   return 0;}
  }catch{return 3;}
 }
}

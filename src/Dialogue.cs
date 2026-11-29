using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;

namespace Replik {
    // The capture loop owns the translation queue and presents replies in dialogue order.
    sealed class Dialogue {
        const int FirstTranslationGap=700;
        const int VisibleReadingGap=500;
        const int MinimumLateCaption=250;
        const int ReturnWindow=1800;
        const int VariationWindow=850;
        const int ConfirmationWindow=650;
        const int MaxWaiting=4;
        const int MaxLag=2500;
        sealed class Cue {
            internal string Text;
            internal float Confidence;
            internal long Seen,LastSeen;
            internal bool QueuedBehindSpeaker;
        }
        sealed class Job : IDisposable {
            internal Cue Cue;
            internal CancellationTokenSource Cancellation;
            internal Task<string> Translation;
            public void Dispose() { Cancellation.Dispose(); }
        }
        readonly Dictionary<string,string> cache=new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
        readonly List<Job> retired=new List<Job>();
        readonly Func<string,CancellationToken,Task<string>> translate;
        readonly int textDifference;
        readonly Queue<Cue> waiting=new Queue<Cue>();
        Cue captured,earlierCapture,visibleCue,scheduled;
        Job pending;
        string shown="",uncertain="";
        long uncertainSeen,blankSince=-1,shownAt,holdUntil;
        bool waitForFrame;

        public Dialogue(Func<string,Task<string>> translate) : this((text,token)=>translate(text)) {}
        public Dialogue(Func<string,CancellationToken,Task<string>> translate,int textDifference=3) {
            this.translate=translate;
            this.textDifference=textDifference;
        }

        bool MatchesText(string text,string previous,bool fuzzy) {
            if(SubtitleText.SameLine(text,previous,false)) return true;
            return textDifference>0 && SubtitleText.SameLine(text,previous,fuzzy,true) &&
                SubtitleText.EditDistanceBelow(text,previous,textDifference);
        }
        bool MatchesCapture(string text,float confidence,Cue cue,long now) {
            if(now-cue.LastSeen>VariationWindow) return SubtitleText.SameLine(text,cue.Text,false);
            return MatchesText(text,cue.Text,Math.Min(confidence,cue.Confidence)<.88f) ||
                (textDifference>0 && (SubtitleText.IsClippedRead(text,cue.Text) ||
                 (shown.Length>0 && cue==visibleCue && blankSince<0 &&
                  ".!?…".IndexOf(cue.Text[cue.Text.Length-1])<0 && SubtitleText.IsClippedRead(cue.Text,text))));
        }
        internal void Observe(string text,float confidence,long now,bool gtaRow=false) {
            text=SubtitleText.Clean(text);
            if(text.Length==0 || confidence<.55f) {
                if(now-uncertainSeen>ConfirmationWindow) uncertain="";
                if(blankSince<0) blankSince=now;
                return;
            }
            if(captured!=null && (blankSince<0 || now-captured.LastSeen<=ReturnWindow) &&
                MatchesCapture(text,confidence,captured,now)) {
                captured.LastSeen=now;
                blankSince=-1;
                uncertain="";
                return;
            }
            if(earlierCapture!=null && earlierCapture.Text.Length>=12 && now-captured.Seen<=350 &&
                now-earlierCapture.LastSeen<=ReturnWindow && MatchesCapture(text,confidence,earlierCapture,now)) {
                earlierCapture.LastSeen=now;
                var intervening=captured;
                captured=earlierCapture;
                earlierCapture=intervening;
                blankSince=-1;
                uncertain="";
                return;
            }
            // Confirm less certain changes on a second frame without delaying clear subtitles.
            bool hasSentenceEnd=".!?…".IndexOf(text[text.Length-1])>=0;
            bool completeGtaRow=gtaRow && confidence>=.76f && hasSentenceEnd;
            bool shortGtaRow=gtaRow && confidence>=.86f && SubtitleText.IsShortUtterance(text);
            bool ambiguousFragment=gtaRow && shown.Length>0 && confidence<.93f && !hasSentenceEnd && !shortGtaRow;
            if(((confidence<.85f && !completeGtaRow) || ambiguousFragment) &&
                (now-uncertainSeen>ConfirmationWindow || !MatchesText(text,uncertain,true))) {
                if(blankSince<0) blankSince=now;
                uncertain=text; uncertainSeen=now;
                return;
            }
            uncertain="";
            blankSince=-1;
            earlierCapture=captured;
            captured=new Cue {Text=text,Confidence=confidence,Seen=now,LastSeen=now};
        }
        void RetirePending() {
            if(pending==null) return;
            pending.Cancellation.Cancel();
            retired.Add(pending);
            pending=null;
        }
        void CollectRetired() {
            for(int i=retired.Count-1;i>=0;i--) {
                var old=retired[i];
                if(!old.Translation.IsCompleted) continue;
                ObserveRetired(old);
                retired.RemoveAt(i);
            }
        }
        static void ObserveRetired(Job job) {
            try {job.Translation.GetAwaiter().GetResult();} catch(Exception) {}
            finally {job.Dispose();}
        }
        async Task<string> Translate(Cue cue,CancellationToken token) {
            var text=await translate(cue.Text,token).ConfigureAwait(false);
            return SubtitleText.CleanTranslation(cue.Text,text);
        }
        string Show(Cue cue,string text) {
            visibleCue=cue;
            if(SubtitleText.SameLine(text,shown,false)) return null;
            shown=text;
            return shown;
        }
        bool Expired(Cue cue,long now) {
            return cue!=captured && now-cue.LastSeen>=MaxLag;
        }
        void StartNext(long now) {
            while(pending==null && waiting.Count>0) {
                var cue=waiting.Dequeue();
                if(Expired(cue,now)) continue;
                string cached;
                var cancellation=new CancellationTokenSource();
                pending=new Job {Cue=cue,Cancellation=cancellation,Translation=cache.TryGetValue(cue.Text,out cached)
                    ? Task.FromResult(cached) : Translate(cue,cancellation.Token)};
            }
        }
        internal string Tick(long now) {
            CollectRetired();
            waitForFrame=false;
            bool hasCaption=shown.Length>0 && visibleCue==captured;
            // Give an accepted reply a brief display window even if OCR has just missed its source.
            long grace=hasCaption?Math.Max(VisibleReadingGap,shownAt-blankSince+MinimumLateCaption):FirstTranslationGap;
            if(uncertain.Length>0 && !hasCaption) grace=0;
            if(waiting.Count>0 || (pending!=null && pending.Cue.QueuedBehindSpeaker)) grace=Math.Max(grace,MaxLag);
            if(blankSince>=0) grace=Math.Max(grace,holdUntil-blankSince);
            var current=blankSince>=0 && now-blankSince>=grace?null:captured;
            if(current==null) {
                waitForFrame=true;
                if(blankSince>=0 && now-blankSince>=ReturnWindow) {
                    RetirePending();
                    waiting.Clear();
                }
                if(pending==null && waiting.Count==0) scheduled=null;
                holdUntil=0;
                return Show(null,"");
            }
            if(current!=scheduled) {
                scheduled=current;
                if(waiting.Count>0 || (pending==null?visibleCue:pending.Cue)!=current) {
                    current.QueuedBehindSpeaker=pending!=null || waiting.Count>0;
                    if(waiting.Count==MaxWaiting) waiting.Dequeue();
                    waiting.Enqueue(current);
                }
            }
            if(pending!=null && Expired(pending.Cue,now)) RetirePending();
            StartNext(now);
            waitForFrame=now<holdUntil;
            if(pending==null || !pending.Translation.IsCompleted || now<holdUntil) {
                if(visibleCue!=null && Expired(visibleCue,now) && now>=holdUntil) return Show(null,"");
                return null;
            }

            string translated;
            var ready=pending.Cue;
            using(var completed=pending) {
                pending=null;
                translated=completed.Translation.GetAwaiter().GetResult();
            }
            if(translated.Length>0) {
                if(cache.Count>=512 && !cache.ContainsKey(ready.Text)) cache.Clear();
                cache[ready.Text]=translated;
            }
            StartNext(now);
            if(translated.Length==0) return ready==current?Show(current,""):null;
            shownAt=now;
            // A late reply may already have a successor ready. Give it time to be read.
            bool catchingUp=ready!=current || pending!=null || ready.QueuedBehindSpeaker;
            holdUntil=catchingUp?now+Math.Max(750,Math.Min(1800,translated.Length*45)):0;
            return Show(ready,translated);
        }
        internal Task NextEvent(Task frame) {
            return pending==null || waitForFrame?frame:Task.WhenAny(frame,pending.Translation);
        }
        internal void Pause() {
            RetirePending();
            waiting.Clear();
            captured=earlierCapture=visibleCue=scheduled=null;
            holdUntil=0;
            shown=uncertain="";
            blankSince=-1;
        }
        internal void Finish() {
            RetirePending();
            foreach(var old in retired) ObserveRetired(old);
            retired.Clear();
        }
    }
}

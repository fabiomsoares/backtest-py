// Export the native MT5 netting result for the notebook's one-bar momentum baseline.
#property strict
#include <Trade/Trade.mqh>

input double Volume = 1.0;
input ulong Magic = 731914;
input string BarsFile = "backtest_m5_bars.csv";
input string DealsFile = "backtest_deals.csv";
input datetime RangeStart = D'2026.12.01 00:00:00';
input datetime RangeEnd = D'2026.12.05 00:00:00';

CTrade trade;
int bars_file = INVALID_HANDLE;
int deals_file = INVALID_HANDLE;
datetime first_m5 = 0;
datetime previous_m5 = 0;
datetime previous_m15 = 0;
bool failed = false;
bool finished = false;

void AbortRun(string message)
{
   Print("REFERENCE ERROR: ", message);
   failed = true;
   TesterStop();
}

int OnInit()
{
   if(!MQLInfoInteger(MQL_TESTER))
   {
      Print("This expert is intended only for the MT5 Strategy Tester.");
      return INIT_FAILED;
   }
   if(AccountInfoInteger(ACCOUNT_MARGIN_MODE) == ACCOUNT_MARGIN_MODE_RETAIL_HEDGING)
   {
      Print("This reference requires a netting account.");
      return INIT_FAILED;
   }
   if(_Period != PERIOD_M5 || Volume <= 0 || RangeStart >= RangeEnd)
   {
      Print("Select M5 and a positive volume.");
      return INIT_FAILED;
   }
   bars_file = FileOpen(BarsFile, FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_COMMON, ',');
   deals_file = FileOpen(DealsFile, FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_COMMON, ',');
   if(bars_file == INVALID_HANDLE || deals_file == INVALID_HANDLE)
   {
      Print("Cannot create reference CSV files: ", GetLastError());
      return INIT_FAILED;
   }
   FileWrite(bars_file, "time", "open", "high", "low", "close");
   FileWrite(deals_file, "time", "entry", "side", "volume", "price", "profit", "commission", "swap");
   trade.SetExpertMagicNumber(Magic);
   trade.SetTypeFillingBySymbol(_Symbol);
   Print("Reference symbol: ", _Symbol, ", account mode: ",
         AccountInfoInteger(ACCOUNT_MARGIN_MODE), ", common files: ",
         TerminalInfoString(TERMINAL_COMMONDATA_PATH), "\\Files");
   return INIT_SUCCEEDED;
}

void OnTick()
{
   if(failed || finished) return;
   datetime current = iTime(_Symbol, PERIOD_M5, 0);
   if(current == 0) { AbortRun("M5 data unavailable"); return; }
   if(current < RangeStart) return;
   if(previous_m5 == 0)
   {
      if(current >= RangeEnd) { AbortRun("no bars in selected range"); return; }
      first_m5 = current;
      previous_m5 = current;
      previous_m15 = iTime(_Symbol, PERIOD_M15, 0);
      return;
   }
   if(current == previous_m5) return;
   datetime completed = iTime(_Symbol, PERIOD_M5, 1);
   if(completed != previous_m5)
   {
      AbortRun("M5 history gap or missing tick; compare the input before proceeding");
      return;
   }
   FileWrite(bars_file, TimeToString(completed, TIME_DATE|TIME_SECONDS),
             DoubleToString(iOpen(_Symbol, PERIOD_M5, 1), _Digits),
             DoubleToString(iHigh(_Symbol, PERIOD_M5, 1), _Digits),
             DoubleToString(iLow(_Symbol, PERIOD_M5, 1), _Digits),
             DoubleToString(iClose(_Symbol, PERIOD_M5, 1), _Digits));
   if(current >= RangeEnd)
   {
      finished = true;
      return;
   }
   previous_m5 = current;
   datetime current_m15 = iTime(_Symbol, PERIOD_M15, 0);
   if(current_m15 == 0) { AbortRun("M15 data unavailable"); return; }
   if(current_m15 == previous_m15) return;
   previous_m15 = current_m15;
   datetime signal_bar = iTime(_Symbol, PERIOD_M15, 1);
   if(signal_bar < first_m5) return;
   bool submitted = true;
   if(PositionSelect(_Symbol))
      submitted = trade.PositionClose(_Symbol);
   else if(iClose(_Symbol, PERIOD_M15, 1) > iOpen(_Symbol, PERIOD_M15, 1))
      submitted = trade.Buy(Volume, _Symbol);
   else
      return;
   uint code = trade.ResultRetcode();
   if(!submitted || (code != TRADE_RETCODE_DONE && code != TRADE_RETCODE_DONE_PARTIAL))
      AbortRun(StringFormat("trade request failed: %u %s", code, trade.ResultRetcodeDescription()));
   if(code == TRADE_RETCODE_DONE_PARTIAL)
      AbortRun("partial market fill is not supported by this comparison");
}

void OnTradeTransaction(const MqlTradeTransaction &trans,
                        const MqlTradeRequest &request,
                        const MqlTradeResult &result)
{
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD || trans.deal == 0) return;
   if(!HistoryDealSelect(trans.deal)) { AbortRun("cannot select deal"); return; }
   if(HistoryDealGetInteger(trans.deal, DEAL_MAGIC) != (long)Magic ||
      HistoryDealGetString(trans.deal, DEAL_SYMBOL) != _Symbol) return;
   ENUM_DEAL_ENTRY entry = (ENUM_DEAL_ENTRY)HistoryDealGetInteger(trans.deal, DEAL_ENTRY);
   ENUM_DEAL_TYPE side = (ENUM_DEAL_TYPE)HistoryDealGetInteger(trans.deal, DEAL_TYPE);
   string entry_text = entry == DEAL_ENTRY_IN ? "IN" :
                       entry == DEAL_ENTRY_OUT ? "OUT" :
                       entry == DEAL_ENTRY_INOUT ? "INOUT" : "OUT_BY";
   string side_text = side == DEAL_TYPE_BUY ? "BUY" :
                      side == DEAL_TYPE_SELL ? "SELL" : "OTHER";
   FileWrite(deals_file,
             TimeToString((datetime)HistoryDealGetInteger(trans.deal, DEAL_TIME), TIME_DATE|TIME_SECONDS),
             entry_text, side_text,
             DoubleToString(HistoryDealGetDouble(trans.deal, DEAL_VOLUME), 8),
             DoubleToString(HistoryDealGetDouble(trans.deal, DEAL_PRICE), _Digits),
             DoubleToString(HistoryDealGetDouble(trans.deal, DEAL_PROFIT), 8),
             DoubleToString(HistoryDealGetDouble(trans.deal, DEAL_COMMISSION), 8),
             DoubleToString(HistoryDealGetDouble(trans.deal, DEAL_SWAP), 8));
}

void OnDeinit(const int reason)
{
   if(bars_file != INVALID_HANDLE) FileClose(bars_file);
   if(deals_file != INVALID_HANDLE) FileClose(deals_file);
   Print("Reference export finished; error=", failed, ", reached range end=",
         finished, ", deinit reason=", reason);
}

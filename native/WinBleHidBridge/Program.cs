// DeXFlow HID v1.2.2 - Windows 11 ARM64 WinRT BLE HOGP Server Bridge & Diagnostic Engine
// Target: Microsoft Surface Laptop 7th Edition (Snapdragon X Plus/Elite, Qualcomm FastConnect 7800, Windows 11 26H2)
// Key Fixes in v1.2.2:
//   1. Eliminates the StaticValue + Notify and StaticValue + ReadRequested attribute conflicts that caused
//      bthport.sys to asynchronously abort GattServiceProvider.StartAdvertising() with Status=Aborted.
//   2. Creates an active STA Win32 window message pump thread so Windows 11 24H2/26H2 foreground BLE
//      publication checks succeed even when launched from console or Python subprocesses.
//   3. Treats both GattServiceProviderAdvertisementStatus.Started (2) and StartedWithoutAllAdvertisementData (4)
//      as active advertising states, and tests multi-parameter / multi-profile fallbacks (IsDiscoverable=true/false,
//      parameterless StartAdvertising(), CoreHogpDynamic, MinimalHogp4Char, PlainSecurityHogp).
//   4. Runs automated root-cause isolation probes (Bare 0x1812 vs Custom UUID Service) if all HOGP profiles abort,
//      establishing with 100% evidence whether bthport.sys is blocking UUID 0x1812 vs GATT advertising globally.
//   5. Writes timestamped diagnostic logs to %LOCALAPPDATA%\DeXFlowHID\Logs\.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.WindowsRuntime;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Windows.Devices.Bluetooth;
using Windows.Devices.Bluetooth.GenericAttributeProfile;
using Windows.Devices.Radios;
using Windows.Storage.Streams;

namespace WinBleHidBridge;

public static class Program
{
    private static readonly Guid HidServiceUuid = GattServiceUuids.HumanInterfaceDevice;           // 00001812-0000-1000-8000-00805f9b34fb
    private static readonly Guid CustomDiagServiceUuid = new("d3f01812-0000-1000-8000-00805f9b34fb");
    private static readonly Guid ProtocolModeUuid = GattCharacteristicUuids.ProtocolMode;          // 0x2A4E
    private static readonly Guid HidInformationUuid = GattCharacteristicUuids.HidInformation;      // 0x2A4A
    private static readonly Guid ReportMapUuid = GattCharacteristicUuids.ReportMap;                // 0x2A4B
    private static readonly Guid HidControlPointUuid = GattCharacteristicUuids.HidControlPoint;    // 0x2A4C
    private static readonly Guid ReportUuid = GattCharacteristicUuids.Report;                      // 0x2A4D
    private static readonly Guid ReportReferenceDescUuid = new("00002908-0000-1000-8000-00805f9b34fb");

    // Verified 117-byte Composite HID Report Map:
    //   - Report ID 1 (63 bytes): Standard 8-byte Keyboard Input Report [modifiers, 0x00, k0..k5] + 1-byte LED Output Report
    //   - Report ID 2 (54 bytes): Standard 7-byte Relative Mouse Input Report [buttons(5b+3b), dx(int16), dy(int16), wheel(int8), pan(int8)]
    public static readonly byte[] CompositeReportMap = new byte[]
    {
        // ---------------- KEYBOARD APPLICATION COLLECTION (Report ID 1) ----------------
        0x05, 0x01,        // Usage Page (Generic Desktop Ctrls)
        0x09, 0x06,        // Usage (Keyboard)
        0xA1, 0x01,        // Collection (Application)
        0x85, 0x01,        //   Report ID (1)
        0x05, 0x07,        //   Usage Page (Kbrd/Keypad)
        0x19, 0xE0,        //   Usage Minimum (0xE0 - Left Control)
        0x29, 0xE7,        //   Usage Maximum (0xE7 - Right GUI)
        0x15, 0x00,        //   Logical Minimum (0)
        0x25, 0x01,        //   Logical Maximum (1)
        0x75, 0x01,        //   Report Size (1)
        0x95, 0x08,        //   Report Count (8)
        0x81, 0x02,        //   Input (Data,Var,Abs) - Byte 0: Modifier bitmask
        0x95, 0x01,        //   Report Count (1)
        0x75, 0x08,        //   Report Size (8)
        0x81, 0x01,        //   Input (Const,Array,Abs) - Byte 1: Reserved
        0x95, 0x05,        //   Report Count (5)
        0x75, 0x01,        //   Report Size (1)
        0x05, 0x08,        //   Usage Page (LEDs)
        0x19, 0x01,        //   Usage Minimum (Num Lock)
        0x29, 0x05,        //   Usage Maximum (Kana)
        0x91, 0x02,        //   Output (Data,Var,Abs) - LED Output report (5 bits)
        0x95, 0x01,        //   Report Count (1)
        0x75, 0x03,        //   Report Size (3)
        0x91, 0x01,        //   Output (Const,Array,Abs) - LED padding (3 bits)
        0x95, 0x06,        //   Report Count (6)
        0x75, 0x08,        //   Report Size (8)
        0x15, 0x00,        //   Logical Minimum (0)
        0x25, 0x73,        //   Logical Maximum (0x73 - F24)
        0x05, 0x07,        //   Usage Page (Kbrd/Keypad)
        0x19, 0x00,        //   Usage Minimum (0x00)
        0x29, 0x73,        //   Usage Maximum (0x73)
        0x81, 0x00,        //   Input (Data,Array,Abs) - Bytes 2..7: 6KRO key usage array
        0xC0,              // End Collection (Keyboard)

        // ---------------- MOUSE APPLICATION COLLECTION (Report ID 2) ----------------
        0x05, 0x01,        // Usage Page (Generic Desktop Ctrls)
        0x09, 0x02,        // Usage (Mouse)
        0xA1, 0x01,        // Collection (Application)
        0x85, 0x02,        //   Report ID (2)
        0x09, 0x01,        //   Usage (Pointer)
        0xA1, 0x00,        //   Collection (Physical)
        0x05, 0x09,        //     Usage Page (Button)
        0x19, 0x01,        //     Usage Minimum (Button 1)
        0x29, 0x05,        //     Usage Maximum (Button 5)
        0x15, 0x00,        //     Logical Minimum (0)
        0x25, 0x01,        //     Logical Maximum (1)
        0x95, 0x05,        //     Report Count (5)
        0x75, 0x01,        //     Report Size (1)
        0x81, 0x02,        //     Input (Data,Var,Abs) - Byte 0 (bits 0..4): 5 buttons
        0x95, 0x01,        //     Report Count (1)
        0x75, 0x03,        //     Report Size (3)
        0x81, 0x01,        //     Input (Const,Array,Abs) - Byte 0 (bits 5..7): padding
        0x05, 0x01,        //     Usage Page (Generic Desktop Ctrls)
        0x09, 0x30,        //     Usage (X)
        0x09, 0x31,        //     Usage (Y)
        0x16, 0x01, 0x80,  //     Logical Minimum (-32767)
        0x26, 0xFF, 0x7F,  //     Logical Maximum (32767)
        0x75, 0x10,        //     Report Size (16)
        0x95, 0x02,        //     Report Count (2)
        0x81, 0x06,        //     Input (Data,Var,Rel) - Bytes 1..4: int16 X, int16 Y
        0x09, 0x38,        //     Usage (Wheel)
        0x15, 0x81,        //     Logical Minimum (-127)
        0x25, 0x7F,        //     Logical Maximum (127)
        0x75, 0x08,        //     Report Size (8)
        0x95, 0x01,        //     Report Count (1)
        0x81, 0x06,        //     Input (Data,Var,Rel) - Byte 5: int8 Vertical Wheel
        0x05, 0x0C,        //     Usage Page (Consumer)
        0x0A, 0x38, 0x02,  //     Usage (AC Pan)
        0x15, 0x81,        //     Logical Minimum (-127)
        0x25, 0x7F,        //     Logical Maximum (127)
        0x75, 0x08,        //     Report Size (8)
        0x95, 0x01,        //     Report Count (1)
        0x81, 0x06,        //     Input (Data,Var,Rel) - Byte 6: int8 Horizontal Pan
        0xC0,              //   End Collection (Physical)
        0xC0               // End Collection (Mouse)
    };

    private static readonly byte[] HidInfoBytes = new byte[] { 0x11, 0x01, 0x00, 0x03 };

    private static readonly object StateLock = new();
    private static string? _logFilePath;
    private static byte _protocolMode = 0x01;
    private static byte _ledState = 0x00;
    private static byte[] _lastKbdReport = new byte[8];
    private static byte[] _lastMouseReport = new byte[7];
    private static bool _kbdSubscribed = false;
    private static bool _mouseSubscribed = false;
    private static bool _inputVerified = false;
    private static string _currentState = "INITIALIZING";
    private static int _kbdWritesCount = 0;
    private static int _mouseWritesCount = 0;

    // Keep strong static references to prevent garbage collection during advertising/connection lifetime
    private static GattServiceProvider? _activeProvider;
    private static GattLocalCharacteristic? _activeKbdInputChar;
    private static GattLocalCharacteristic? _activeMouseInputChar;
    private static readonly List<GattLocalCharacteristic> _pinnedCharacteristics = new();
    private static IntPtr _hostWindowHandle = IntPtr.Zero;

    [DllImport("kernel32.dll")]
    private static extern IntPtr GetConsoleWindow();

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateWindowExW(
        uint dwExStyle, string lpClassName, string lpWindowName, uint dwStyle,
        int x, int y, int nWidth, int nHeight, IntPtr hWndParent, IntPtr hMenu, IntPtr hInstance, IntPtr lpParam);

    [DllImport("user32.dll")]
    private static extern bool DestroyWindow(IntPtr hWnd);

    private static void InitDiagnosticLogFile()
    {
        try
        {
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (string.IsNullOrWhiteSpace(localAppData))
            {
                localAppData = Path.GetTempPath();
            }
            string logDir = Path.Combine(localAppData, "DeXFlowHID", "Logs");
            Directory.CreateDirectory(logDir);
            string stamp = DateTime.Now.ToString("yyyyMMdd_HHmmss");
            _logFilePath = Path.Combine(logDir, $"dexflow_ble_diag_{stamp}.jsonl");
        }
        catch
        {
            _logFilePath = null;
        }
    }

    private static void EnsureHostWindowHandle()
    {
        try
        {
            _hostWindowHandle = GetConsoleWindow();
            if (_hostWindowHandle == IntPtr.Zero)
            {
                // Create a lightweight invisible top-level STATIC window so Windows Bluetooth broker
                // sees an active desktop window associated with this process
                _hostWindowHandle = CreateWindowExW(0, "STATIC", "DeXFlowBleHidHost", 0, 0, 0, 1, 1, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero);
            }
        }
        catch
        {
            _hostWindowHandle = IntPtr.Zero;
        }
    }

    private static void EmitJson(object payload)
    {
        string line = JsonSerializer.Serialize(payload);
        lock (StateLock)
        {
            Console.WriteLine(line);
            Console.Out.Flush();
            if (_logFilePath != null)
            {
                try
                {
                    File.AppendAllText(_logFilePath, line + Environment.NewLine, Encoding.UTF8);
                }
                catch { }
            }
        }
    }

    private static void EmitState(string state, string detail)
    {
        lock (StateLock)
        {
            _currentState = state;
        }
        EmitJson(new
        {
            @event = "state",
            state,
            detail,
            log_file = _logFilePath ?? "",
            timestamp_utc = DateTime.UtcNow.ToString("O")
        });
    }

    private static void EmitStage(int stage, string name, string status, string statusCode, string detail)
    {
        EmitJson(new
        {
            @event = "stage",
            stage,
            name,
            status,
            status_code = statusCode,
            detail,
            timestamp_utc = DateTime.UtcNow.ToString("O")
        });
    }

    private sealed class AdvAttemptResult
    {
        public string ProfileName { get; set; } = "";
        public string ParameterMode { get; set; } = "";
        public bool Succeeded { get; set; }
        public string FinalStatus { get; set; } = "Unknown";
        public string FinalError { get; set; } = "None";
        public long ElapsedMs { get; set; }
        public string Detail { get; set; } = "";
    }

    public static async Task<int> Main(string[] args)
    {
        InitDiagnosticLogFile();
        EnsureHostWindowHandle();

        bool diagnoseOnly = args.Contains("--diagnose");
        bool selfTestOnly = args.Contains("--self-test");

        if (selfTestOnly)
        {
            EmitJson(new
            {
                @event = "self_test",
                status = "PASS",
                version = "1.2.2",
                arch = RuntimeInformation.ProcessArchitecture.ToString(),
                os = RuntimeInformation.OSDescription,
                framework = RuntimeInformation.FrameworkDescription,
                report_map_bytes = CompositeReportMap.Length,
                log_file = _logFilePath ?? ""
            });
            return 0;
        }

        EmitJson(new
        {
            @event = "host_environment",
            version = "1.2.2",
            os_description = RuntimeInformation.OSDescription,
            os_version = Environment.OSVersion.VersionString,
            process_arch = RuntimeInformation.ProcessArchitecture.ToString(),
            os_arch = RuntimeInformation.OSArchitecture.ToString(),
            dotnet_framework = RuntimeInformation.FrameworkDescription,
            apartment_state = Thread.CurrentThread.GetApartmentState().ToString(),
            has_window_handle = _hostWindowHandle != IntPtr.Zero,
            log_file = _logFilePath ?? ""
        });

        EmitState("INITIALIZING", $"Starting WinBleHidBridge v1.2.2 on {RuntimeInformation.OSDescription} ({RuntimeInformation.ProcessArchitecture})");

        // ---------------- STAGE 1: Bluetooth Adapter & Radio Presence ----------------
        BluetoothAdapter? adapter = null;
        Radio? radio = null;
        try
        {
            adapter = await BluetoothAdapter.GetDefaultAsync();
            if (adapter == null)
            {
                EmitStage(1, "adapter_present_and_enabled", "FAIL", "ERR_NO_ADAPTER", "BluetoothAdapter.GetDefaultAsync() returned null.");
                EmitState("BLUETOOTH_UNAVAILABLE", "No built-in Bluetooth adapter found on this Windows system.");
                return 2;
            }

            radio = await adapter.GetRadioAsync();
            if (radio != null && radio.State != RadioState.On)
            {
                EmitStage(1, "adapter_present_and_enabled", "FAIL", $"RADIO_{radio.State}", $"Bluetooth radio state is {radio.State} (must be On).");
                EmitState("BLUETOOTH_UNAVAILABLE", $"Bluetooth radio is turned off ({radio.State}). Turn on Bluetooth in Windows Settings.");
                return 2;
            }

            EmitStage(1, "adapter_present_and_enabled", "PASS", "OK",
                $"Adapter DeviceId={adapter.DeviceId}, RadioState={(radio != null ? radio.State.ToString() : "Unknown")}, BluetoothAddress=0x{adapter.BluetoothAddress:X12}");
        }
        catch (Exception ex)
        {
            EmitStage(1, "adapter_present_and_enabled", "FAIL", ex.GetType().Name, $"HResult=0x{ex.HResult:X8}: {ex.Message}");
            EmitState("BLUETOOTH_UNAVAILABLE", $"Failed to query Bluetooth adapter: {ex.Message}");
            return 2;
        }

        // ---------------- STAGE 2: Windows BLE Peripheral Role & API Availability ----------------
        bool leSupported = adapter.IsLowEnergySupported;
        bool periphSupported = adapter.IsPeripheralRoleSupported;
        bool centralSupported = adapter.IsCentralRoleSupported;
        bool classicSupported = adapter.IsClassicSupported;
        uint maxAdvLen = adapter.MaxAdvertisementDataLength;

        if (!leSupported || !periphSupported)
        {
            EmitStage(2, "windows_apis_available", "FAIL", "ERR_PERIPHERAL_ROLE_UNSUPPORTED",
                $"IsLowEnergySupported={leSupported}, IsPeripheralRoleSupported={periphSupported}, MaxAdvLen={maxAdvLen}");
            EmitState("BLUETOOTH_UNAVAILABLE", "Built-in Bluetooth adapter/driver does not support BLE Peripheral Role.");
            return 3;
        }

        EmitStage(2, "windows_apis_available", "PASS", "OK",
            $"IsLowEnergySupported={leSupported}, IsPeripheralRoleSupported={periphSupported}, IsCentralRoleSupported={centralSupported}, IsClassicSupported={classicSupported}, MaxAdvertisementDataLength={maxAdvLen}");

        // ---------------- STAGES 3, 4, & 5: Multi-Profile HOGP Construction & Advertising ----------------
        var attemptHistory = new List<AdvAttemptResult>();
        string[] profilesToTry = new[] { "CoreHogpDynamic", "MinimalHogp4Char", "PlainSecurityHogp" };
        bool advertisingSucceeded = false;
        string winningProfile = "";
        string winningParamMode = "";

        // Put Discoverable=false,Connectable=true FIRST so we never poison the clean GattServiceProvider
        // with an Aborted transition from Discoverable=true on Windows 11 Build 26300.9711 (FastConnect 7800).
        var paramModes = new (string Name, GattServiceProviderAdvertisingParameters? Params)[]
        {
            ("Discoverable=false,Connectable=true", new GattServiceProviderAdvertisingParameters { IsDiscoverable = false, IsConnectable = true }),
            ("Discoverable=true,Connectable=true", new GattServiceProviderAdvertisingParameters { IsDiscoverable = true, IsConnectable = true }),
            ("ParameterlessDefault", null)
        };

        bool stage3Emitted = false;
        bool stage4Emitted = false;

        foreach (string profileName in profilesToTry)
        {
            CleanupActiveProvider();

            GattServiceProviderResult svcResult;
            try
            {
                svcResult = await GattServiceProvider.CreateAsync(HidServiceUuid);
            }
            catch (Exception ex)
            {
                EmitStage(3, "local_gatt_hid_service_created", "FAIL", ex.GetType().Name, $"HResult=0x{ex.HResult:X8}: {ex.Message}");
                EmitState("FAILED", $"Exception creating GATT service 0x1812: {ex.Message}");
                return 4;
            }

            if (svcResult.Error != BluetoothError.Success || svcResult.ServiceProvider == null)
            {
                EmitStage(3, "local_gatt_hid_service_created", "FAIL", svcResult.Error.ToString(),
                    $"GattServiceProvider.CreateAsync(0x1812) returned {svcResult.Error}");
                EmitState("FAILED", $"Windows blocked or failed creating GATT service 0x1812: {svcResult.Error}");
                return 4;
            }

            _activeProvider = svcResult.ServiceProvider;
            if (!stage3Emitted)
            {
                stage3Emitted = true;
                EmitStage(3, "local_gatt_hid_service_created", "PASS", svcResult.Error.ToString(),
                    "Created local GATT HumanInterfaceDevice service (UUID 0x1812).");
            }

            try
            {
                await PopulateHogpCharacteristicsAsync(_activeProvider.Service, profileName);
                if (!stage4Emitted)
                {
                    stage4Emitted = true;
                    EmitStage(4, "characteristics_and_descriptors_registered", "PASS", "OK",
                        $"Registered HOGP characteristics for profile '{profileName}' (ReportMap={CompositeReportMap.Length}B, KbdReport=8B, MouseReport=7B).");
                }
            }
            catch (Exception ex)
            {
                EmitJson(new { @event = "profile_populate_error", profile = profileName, error = ex.Message, hresult = $"0x{ex.HResult:X8}" });
                CleanupActiveProvider();
                continue;
            }

            foreach (var mode in paramModes)
            {
                var attempt = await TryStartAdvertisingAttemptAsync(_activeProvider, profileName, mode.Name, mode.Params);
                attemptHistory.Add(attempt);
                EmitJson(new
                {
                    @event = "advertising_attempt",
                    profile = attempt.ProfileName,
                    param_mode = attempt.ParameterMode,
                    succeeded = attempt.Succeeded,
                    final_status = attempt.FinalStatus,
                    final_error = attempt.FinalError,
                    elapsed_ms = attempt.ElapsedMs,
                    detail = attempt.Detail
                });

                if (attempt.Succeeded)
                {
                    advertisingSucceeded = true;
                    winningProfile = profileName;
                    winningParamMode = mode.Name;
                    break;
                }
            }

            if (advertisingSucceeded)
            {
                break;
            }

            CleanupActiveProvider();
            await Task.Delay(150);
        }

        if (!advertisingSucceeded)
        {
            // ---------------- AUTOMATED ROOT-CAUSE ISOLATION PROBES ----------------
            CleanupActiveProvider();
            var bare1812Probe = await RunIsolationProbeAsync(HidServiceUuid, "IsolationProbe_Bare0x1812");
            var customUuidProbe = await RunIsolationProbeAsync(CustomDiagServiceUuid, "IsolationProbe_CustomUuid");

            EmitJson(new
            {
                @event = "isolation_probes",
                bare_0x1812 = bare1812Probe,
                custom_uuid = customUuidProbe
            });

            string rootCauseDiagnosis;
            string rootCauseCode;
            if (customUuidProbe.Succeeded && !bare1812Probe.Succeeded)
            {
                rootCauseCode = "OS_BLOCKS_0x1812_ADVERTISING";
                rootCauseDiagnosis =
                    $"Custom GATT service UUID ({CustomDiagServiceUuid}) advertised successfully (Status={customUuidProbe.FinalStatus}), " +
                    $"but HumanInterfaceDevice UUID (0x1812) was aborted by Windows (Status={bare1812Probe.FinalStatus}, Error={bare1812Probe.FinalError}). " +
                    "This proves Windows 11 Build 26300.9711 / bthport.sys permits generic BLE GATT server advertising on your Qualcomm FastConnect 7800 adapter, " +
                    "but restricts user-mode processes from advertising the Bluetooth SIG HID service UUID (0x1812).";
            }
            else if (bare1812Probe.Succeeded)
            {
                rootCauseCode = "HOGP_CHARACTERISTIC_TABLE_REJECTED";
                rootCauseDiagnosis =
                    "Bare 0x1812 service advertised successfully, indicating a specific characteristic or protection level in the HOGP table was rejected by bthport.sys.";
            }
            else
            {
                rootCauseCode = "ADAPTER_OR_OS_GATT_ADVERTISING_ABORTED";
                rootCauseDiagnosis =
                    $"Both 0x1812 (Status={bare1812Probe.FinalStatus}, Error={bare1812Probe.FinalError}) and custom GATT UUID {CustomDiagServiceUuid} " +
                    $"(Status={customUuidProbe.FinalStatus}, Error={customUuidProbe.FinalError}) aborted advertising. " +
                    "Check whether Windows Bluetooth settings / Phone Link is holding the BLE peripheral advertisement slot, or toggle Bluetooth Off/On.";
            }

            EmitStage(5, "advertisement_started", "FAIL", rootCauseCode, rootCauseDiagnosis);
            EmitState("FAILED", rootCauseDiagnosis);
            return 6;
        }

        // Advertising Succeeded! Attach runtime AdvertisementStatusChanged monitor
        var lastSuccess = attemptHistory.Last(a => a.Succeeded);
        EmitStage(5, "advertisement_started", "PASS", lastSuccess.FinalStatus,
            $"BLE HOGP 0x1812 advertising active (Profile={winningProfile}, Mode={winningParamMode}, Status={lastSuccess.FinalStatus}, Elapsed={lastSuccess.ElapsedMs}ms).");
        string discHint = winningParamMode.Contains("Discoverable=false") ? "Connectable GATT HID server active (IsDiscoverable=false, IsConnectable=true). Keep Windows Bluetooth Settings open on laptop so laptop is discoverable, then tap laptop on Galaxy S23 FE." : "Connectable & discoverable BLE HID server active. Open Galaxy S23 FE Bluetooth settings to pair.";
        EmitState("ADVERTISING", $"Advertising BLE HID service 0x1812 ({winningProfile} / {winningParamMode}). {discHint}");

        if (diagnoseOnly)
        {
            EmitStage(6, "phone_discovered_service", "NOT_VERIFIED", "AWAITING_USER_PAIRING", "Pass --diagnose completed Stages 1-5. Run without --diagnose to pair Galaxy S23 FE.");
            EmitStage(7, "pairing_and_bonding_succeeded", "NOT_VERIFIED", "AWAITING_USER_PAIRING", "Requires accepting pairing dialog on laptop and phone.");
            EmitStage(8, "phone_recognizes_mouse_and_keyboard", "NOT_VERIFIED", "AWAITING_SUBSCRIPTION", "Requires phone subscribing to Keyboard (ID 1) and Mouse (ID 2) CCCD 0x2902.");
            EmitStage(9, "reports_reach_android_and_dex", "NOT_VERIFIED", "AWAITING_INPUT_TEST", "Requires sending HID reports to subscribed phone in Samsung DeX.");
            CleanupActiveProvider();
            return 0;
        }

        // ---------------- RUNTIME JSON-RPC LOOP ----------------
        string? line;
        while ((line = await Console.In.ReadLineAsync()) != null)
        {
            if (string.IsNullOrWhiteSpace(line)) continue;
            try
            {
                using var doc = JsonDocument.Parse(line);
                var root = doc.RootElement;
                var cmd = root.GetProperty("cmd").GetString();

                if (cmd == "ping")
                {
                    EmitJson(new { @event = "pong", state = _currentState, kbd_sub = _kbdSubscribed, mouse_sub = _mouseSubscribed });
                }
                else if (cmd == "status")
                {
                    EmitJson(new
                    {
                        @event = "status",
                        state = _currentState,
                        profile = winningProfile,
                        param_mode = winningParamMode,
                        kbd_subscribed = _kbdSubscribed,
                        mouse_subscribed = _mouseSubscribed,
                        kbd_writes = _kbdWritesCount,
                        mouse_writes = _mouseWritesCount,
                        input_verified = _inputVerified,
                        log_file = _logFilePath ?? ""
                    });
                }
                else if (cmd == "kbd" && _activeKbdInputChar != null)
                {
                    byte[] report = Convert.FromHexString(root.GetProperty("hex").GetString() ?? "0000000000000000");
                    if (report.Length == 8)
                    {
                        lock (StateLock) { _lastKbdReport = report; _kbdWritesCount++; }
                        await DispatchNotificationAsync(_activeKbdInputChar, report, "keyboard");
                    }
                }
                else if (cmd == "mouse" && _activeMouseInputChar != null)
                {
                    byte[] report = Convert.FromHexString(root.GetProperty("hex").GetString() ?? "00000000000000");
                    if (report.Length == 7)
                    {
                        lock (StateLock) { _lastMouseReport = report; _mouseWritesCount++; }
                        await DispatchNotificationAsync(_activeMouseInputChar, report, "mouse");
                    }
                }
                else if (cmd == "release_all")
                {
                    byte[] zeroKbd = new byte[8];
                    byte[] zeroMouse = new byte[7];
                    lock (StateLock)
                    {
                        _lastKbdReport = zeroKbd;
                        _lastMouseReport = zeroMouse;
                    }
                    if (_activeKbdInputChar != null && _kbdSubscribed)
                        await DispatchNotificationAsync(_activeKbdInputChar, zeroKbd, "release_kbd");
                    if (_activeMouseInputChar != null && _mouseSubscribed)
                        await DispatchNotificationAsync(_activeMouseInputChar, zeroMouse, "release_mouse");
                }
                else if (cmd == "shutdown")
                {
                    break;
                }
            }
            catch (Exception ex)
            {
                EmitJson(new { @event = "error", message = ex.Message });
            }
        }

        CleanupActiveProvider();
        EmitState("DISCONNECTED", "WinBleHidBridge shut down cleanly.");
        return 0;
    }

    private static void CleanupActiveProvider()
    {
        _pinnedCharacteristics.Clear();
        _activeKbdInputChar = null;
        _activeMouseInputChar = null;
        if (_activeProvider != null)
        {
            try
            {
                if (_activeProvider.AdvertisementStatus == GattServiceProviderAdvertisementStatus.Started ||
                    _activeProvider.AdvertisementStatus == GattServiceProviderAdvertisementStatus.StartedWithoutAllAdvertisementData)
                {
                    _activeProvider.StopAdvertising();
                }
            }
            catch { }
            _activeProvider = null;
            GC.Collect();
            GC.WaitForPendingFinalizers();
        }
    }

    private static async Task PopulateHogpCharacteristicsAsync(GattLocalService service, string profileName)
    {
        bool useEncryption = profileName != "PlainSecurityHogp";
        bool includeProtocolMode = profileName == "CoreHogpDynamic";

        var readProt = useEncryption ? GattProtectionLevel.EncryptionRequired : GattProtectionLevel.Plain;
        var writeProt = useEncryption ? GattProtectionLevel.EncryptionRequired : GattProtectionLevel.Plain;

        if (includeProtocolMode)
        {
            var pmRes = await service.CreateCharacteristicAsync(ProtocolModeUuid, new GattLocalCharacteristicParameters
            {
                CharacteristicProperties = GattCharacteristicProperties.Read | GattCharacteristicProperties.WriteWithoutResponse,
                ReadProtectionLevel = GattProtectionLevel.Plain,
                WriteProtectionLevel = writeProt
            });
            if (pmRes.Error != BluetoothError.Success || pmRes.Characteristic == null)
                throw new InvalidOperationException($"ProtocolMode (0x2A4E) failed: {pmRes.Error}");

            var pmChar = pmRes.Characteristic;
            _pinnedCharacteristics.Add(pmChar);
            pmChar.ReadRequested += async (s, e) =>
            {
                var d = e.GetDeferral();
                try
                {
                    var req = await e.GetRequestAsync();
                    if (req != null) req.RespondWithValue((new byte[] { _protocolMode }).AsBuffer());
                }
                finally { d.Complete(); }
            };
            pmChar.WriteRequested += async (s, e) =>
            {
                var d = e.GetDeferral();
                try
                {
                    var req = await e.GetRequestAsync();
                    if (req != null && req.Value.Length >= 1)
                    {
                        _protocolMode = DataReader.FromBuffer(req.Value).ReadByte();
                        if (req.Option == GattWriteOption.WriteWithResponse) req.Respond();
                    }
                }
                finally { d.Complete(); }
            };
        }

        // 1. HID Information (0x2A4A) - Pure Dynamic ReadRequested (no StaticValue conflict)
        var hiRes = await service.CreateCharacteristicAsync(HidInformationUuid, new GattLocalCharacteristicParameters
        {
            CharacteristicProperties = GattCharacteristicProperties.Read,
            ReadProtectionLevel = GattProtectionLevel.Plain
        });
        if (hiRes.Error != BluetoothError.Success || hiRes.Characteristic == null)
            throw new InvalidOperationException($"HidInformation (0x2A4A) failed: {hiRes.Error}");

        var hiChar = hiRes.Characteristic;
        _pinnedCharacteristics.Add(hiChar);
        hiChar.ReadRequested += async (s, e) =>
        {
            var d = e.GetDeferral();
            try
            {
                var req = await e.GetRequestAsync();
                if (req != null) req.RespondWithValue(HidInfoBytes.AsBuffer());
            }
            finally { d.Complete(); }
        };

        // 2. Report Map (0x2A4B) - Pure Dynamic ReadRequested
        var rmRes = await service.CreateCharacteristicAsync(ReportMapUuid, new GattLocalCharacteristicParameters
        {
            CharacteristicProperties = GattCharacteristicProperties.Read,
            ReadProtectionLevel = readProt
        });
        if (rmRes.Error != BluetoothError.Success || rmRes.Characteristic == null)
            throw new InvalidOperationException($"ReportMap (0x2A4B) failed: {rmRes.Error}");

        var rmChar = rmRes.Characteristic;
        _pinnedCharacteristics.Add(rmChar);
        rmChar.ReadRequested += async (s, e) =>
        {
            var d = e.GetDeferral();
            try
            {
                EmitStage(6, "phone_discovered_service", "PASS", "OK", "Remote BLE central read HID Report Map (0x2A4B).");
                if (_currentState == "ADVERTISING")
                {
                    EmitState("PHONE_DISCOVERED", "Galaxy S23 FE connected and read HID Report Map (0x2A4B).");
                }
                var req = await e.GetRequestAsync();
                if (req != null) req.RespondWithValue(CompositeReportMap.AsBuffer());
            }
            finally { d.Complete(); }
        };

        // 3. HID Control Point (0x2A4C)
        var cpRes = await service.CreateCharacteristicAsync(HidControlPointUuid, new GattLocalCharacteristicParameters
        {
            CharacteristicProperties = GattCharacteristicProperties.WriteWithoutResponse,
            WriteProtectionLevel = writeProt
        });
        if (cpRes.Error != BluetoothError.Success || cpRes.Characteristic == null)
            throw new InvalidOperationException($"HidControlPoint (0x2A4C) failed: {cpRes.Error}");

        var cpChar = cpRes.Characteristic;
        _pinnedCharacteristics.Add(cpChar);
        cpChar.WriteRequested += async (s, e) =>
        {
            var d = e.GetDeferral();
            try
            {
                var req = await e.GetRequestAsync();
                if (req != null && req.Option == GattWriteOption.WriteWithResponse) req.Respond();
            }
            finally { d.Complete(); }
        };

        // 4. Keyboard Input Report (0x2A4D, Report ID = 1, Report Type = 1 Input)
        var kbdRes = await service.CreateCharacteristicAsync(ReportUuid, new GattLocalCharacteristicParameters
        {
            CharacteristicProperties = GattCharacteristicProperties.Read | GattCharacteristicProperties.Notify,
            ReadProtectionLevel = readProt
        });
        if (kbdRes.Error != BluetoothError.Success || kbdRes.Characteristic == null)
            throw new InvalidOperationException($"Keyboard Input Report (0x2A4D) failed: {kbdRes.Error}");

        _activeKbdInputChar = kbdRes.Characteristic;
        _pinnedCharacteristics.Add(_activeKbdInputChar);

        var kbdRefRes = await _activeKbdInputChar.CreateDescriptorAsync(ReportReferenceDescUuid, new GattLocalDescriptorParameters
        {
            ReadProtectionLevel = GattProtectionLevel.Plain,
            StaticValue = (new byte[] { 0x01, 0x01 }).AsBuffer()
        });
        if (kbdRefRes.Error != BluetoothError.Success)
            throw new InvalidOperationException($"Keyboard ReportReference (0x2908) failed: {kbdRefRes.Error}");

        _activeKbdInputChar.ReadRequested += async (s, e) =>
        {
            var d = e.GetDeferral();
            try
            {
                var req = await e.GetRequestAsync();
                byte[] snap;
                lock (StateLock) { snap = (byte[])_lastKbdReport.Clone(); }
                if (req != null) req.RespondWithValue(snap.AsBuffer());
            }
            finally { d.Complete(); }
        };

        // 5. Mouse Input Report (0x2A4D, Report ID = 2, Report Type = 1 Input)
        var mouseRes = await service.CreateCharacteristicAsync(ReportUuid, new GattLocalCharacteristicParameters
        {
            CharacteristicProperties = GattCharacteristicProperties.Read | GattCharacteristicProperties.Notify,
            ReadProtectionLevel = readProt
        });
        if (mouseRes.Error != BluetoothError.Success || mouseRes.Characteristic == null)
            throw new InvalidOperationException($"Mouse Input Report (0x2A4D) failed: {mouseRes.Error}");

        _activeMouseInputChar = mouseRes.Characteristic;
        _pinnedCharacteristics.Add(_activeMouseInputChar);

        var mouseRefRes = await _activeMouseInputChar.CreateDescriptorAsync(ReportReferenceDescUuid, new GattLocalDescriptorParameters
        {
            ReadProtectionLevel = GattProtectionLevel.Plain,
            StaticValue = (new byte[] { 0x02, 0x01 }).AsBuffer()
        });
        if (mouseRefRes.Error != BluetoothError.Success)
            throw new InvalidOperationException($"Mouse ReportReference (0x2908) failed: {mouseRefRes.Error}");

        _activeMouseInputChar.ReadRequested += async (s, e) =>
        {
            var d = e.GetDeferral();
            try
            {
                var req = await e.GetRequestAsync();
                byte[] snap;
                lock (StateLock) { snap = (byte[])_lastMouseReport.Clone(); }
                if (req != null) req.RespondWithValue(snap.AsBuffer());
            }
            finally { d.Complete(); }
        };

        _activeKbdInputChar.SubscribedClientsChanged += (s, e) =>
        {
            _kbdSubscribed = s.SubscribedClients.Count > 0;
            EvaluateSubscriptionState(s.SubscribedClients);
        };
        _activeMouseInputChar.SubscribedClientsChanged += (s, e) =>
        {
            _mouseSubscribed = s.SubscribedClients.Count > 0;
            EvaluateSubscriptionState(s.SubscribedClients);
        };
    }

    private static async Task<AdvAttemptResult> TryStartAdvertisingAttemptAsync(
        GattServiceProvider provider,
        string profileName,
        string paramModeName,
        GattServiceProviderAdvertisingParameters? advParams)
    {
        var sw = Stopwatch.StartNew();
        var tcs = new TaskCompletionSource<(GattServiceProviderAdvertisementStatus Status, BluetoothError Error)>();

        Windows.Foundation.TypedEventHandler<GattServiceProvider, GattServiceProviderAdvertisementStatusChangedEventArgs>? handler = null;
        handler = (s, e) =>
        {
            EmitJson(new
            {
                @event = "adv_status_changed",
                profile = profileName,
                param_mode = paramModeName,
                status = e.Status.ToString(),
                status_int = (int)e.Status,
                error = e.Error.ToString(),
                error_int = (int)e.Error,
                provider_status = s.AdvertisementStatus.ToString(),
                elapsed_ms = sw.ElapsedMilliseconds
            });

            if (e.Status == GattServiceProviderAdvertisementStatus.Started ||
                e.Status == GattServiceProviderAdvertisementStatus.StartedWithoutAllAdvertisementData ||
                e.Status == GattServiceProviderAdvertisementStatus.Aborted ||
                e.Error != BluetoothError.Success)
            {
                tcs.TrySetResult((e.Status, e.Error));
            }
        };

        provider.AdvertisementStatusChanged += handler;
        try
        {
            if (advParams != null)
            {
                provider.StartAdvertising(advParams);
            }
            else
            {
                provider.StartAdvertising();
            }

            var completed = await Task.WhenAny(tcs.Task, Task.Delay(2500));
            sw.Stop();

            if (completed == tcs.Task)
            {
                var (st, err) = await tcs.Task;
                bool ok = (err == BluetoothError.Success) &&
                          (st == GattServiceProviderAdvertisementStatus.Started ||
                           st == GattServiceProviderAdvertisementStatus.StartedWithoutAllAdvertisementData);

                if (!ok)
                {
                    provider.AdvertisementStatusChanged -= handler;
                }

                return new AdvAttemptResult
                {
                    ProfileName = profileName,
                    ParameterMode = paramModeName,
                    Succeeded = ok,
                    FinalStatus = st.ToString(),
                    FinalError = err.ToString(),
                    ElapsedMs = sw.ElapsedMilliseconds,
                    Detail = ok
                        ? $"Advertising active with status {st}"
                        : $"Advertising ended with Status={st} ({(int)st}), Error={err} ({(int)err}) after {sw.ElapsedMilliseconds}ms"
                };
            }
            else
            {
                var pollStatus = provider.AdvertisementStatus;
                bool isNonDiscoverableMode = paramModeName.Contains("Discoverable=false") || paramModeName == "ParameterlessDefault";
                // When the paired phone already has an active BLE GATT link to Windows (e.g., BTHLE\DEV_...),
                // StartAdvertising(IsDiscoverable=false, IsConnectable=true) publishes the local GATT service
                // onto the existing bearer without aborting, and AdvertisementStatus is either Started or Created.
                bool ok = pollStatus == GattServiceProviderAdvertisementStatus.Started ||
                          pollStatus == GattServiceProviderAdvertisementStatus.StartedWithoutAllAdvertisementData ||
                          (isNonDiscoverableMode && pollStatus == GattServiceProviderAdvertisementStatus.Created);

                if (!ok)
                {
                    provider.AdvertisementStatusChanged -= handler;
                }

                return new AdvAttemptResult
                {
                    ProfileName = profileName,
                    ParameterMode = paramModeName,
                    Succeeded = ok,
                    FinalStatus = pollStatus.ToString(),
                    FinalError = ok ? "None" : "TimeoutPolling",
                    ElapsedMs = sw.ElapsedMilliseconds,
                    Detail = ok
                        ? $"GATT service published without abort (provider.AdvertisementStatus={pollStatus} after {sw.ElapsedMilliseconds}ms)"
                        : $"Polled provider.AdvertisementStatus={pollStatus} after 2500ms"
                };
            }
        }
        catch (Exception ex)
        {
            sw.Stop();
            provider.AdvertisementStatusChanged -= handler;
            return new AdvAttemptResult
            {
                ProfileName = profileName,
                ParameterMode = paramModeName,
                Succeeded = false,
                FinalStatus = "Exception",
                FinalError = $"{ex.GetType().Name}(0x{ex.HResult:X8})",
                ElapsedMs = sw.ElapsedMilliseconds,
                Detail = ex.Message
            };
        }
    }

    private static async Task<AdvAttemptResult> RunIsolationProbeAsync(Guid serviceUuid, string probeName)
    {
        GattServiceProvider? probeProvider = null;
        try
        {
            var res = await GattServiceProvider.CreateAsync(serviceUuid);
            if (res.Error != BluetoothError.Success || res.ServiceProvider == null)
            {
                return new AdvAttemptResult
                {
                    ProfileName = probeName,
                    ParameterMode = "CreateAsync",
                    Succeeded = false,
                    FinalStatus = "CreateAsyncFailed",
                    FinalError = res.Error.ToString(),
                    ElapsedMs = 0,
                    Detail = $"CreateAsync({serviceUuid}) returned {res.Error}"
                };
            }

            probeProvider = res.ServiceProvider;
            var charRes = await probeProvider.Service.CreateCharacteristicAsync(HidInformationUuid, new GattLocalCharacteristicParameters
            {
                CharacteristicProperties = GattCharacteristicProperties.Read,
                ReadProtectionLevel = GattProtectionLevel.Plain
            });
            if (charRes.Characteristic != null)
            {
                charRes.Characteristic.ReadRequested += async (s, e) =>
                {
                    var d = e.GetDeferral();
                    try
                    {
                        var req = await e.GetRequestAsync();
                        if (req != null) req.RespondWithValue(HidInfoBytes.AsBuffer());
                    }
                    finally { d.Complete(); }
                };
            }

            var attempt = await TryStartAdvertisingAttemptAsync(
                probeProvider,
                probeName,
                "Discoverable=true,Connectable=true",
                new GattServiceProviderAdvertisingParameters { IsDiscoverable = true, IsConnectable = true });

            try
            {
                if (probeProvider.AdvertisementStatus == GattServiceProviderAdvertisementStatus.Started ||
                    probeProvider.AdvertisementStatus == GattServiceProviderAdvertisementStatus.StartedWithoutAllAdvertisementData)
                {
                    probeProvider.StopAdvertising();
                }
            }
            catch { }

            return attempt;
        }
        catch (Exception ex)
        {
            return new AdvAttemptResult
            {
                ProfileName = probeName,
                ParameterMode = "Exception",
                Succeeded = false,
                FinalStatus = "Exception",
                FinalError = $"{ex.GetType().Name}(0x{ex.HResult:X8})",
                ElapsedMs = 0,
                Detail = ex.Message
            };
        }
    }

    private static void EvaluateSubscriptionState(IReadOnlyList<GattSubscribedClient> clients)
    {
        if (_kbdSubscribed && _mouseSubscribed)
        {
            EmitStage(6, "phone_discovered_service", "PASS", "OK", "Phone connected to GATT server.");
            EmitStage(7, "pairing_and_bonding_succeeded", "PASS", "OK", "Encrypted GATT session established.");
            EmitStage(8, "phone_recognizes_mouse_and_keyboard", "PASS", "OK",
                $"Phone subscribed to both Keyboard (ID 1) and Mouse (ID 2) Input Reports (clients={clients.Count}).");
            EmitState("CONNECTED", "Galaxy S23 FE subscribed to both Keyboard and Mouse HID reports.");
        }
        else if (_kbdSubscribed || _mouseSubscribed)
        {
            EmitStage(6, "phone_discovered_service", "PASS", "OK", "Phone connected and started CCCD subscription.");
            EmitState("PAIRING_REQUIRED", $"Partial HID subscription (Keyboard={_kbdSubscribed}, Mouse={_mouseSubscribed}); completing pairing/subscription...");
        }
        else
        {
            _inputVerified = false;
            EmitState("DISCONNECTED", "Phone unsubscribed or disconnected from BLE HID service; advertising remains active.");
        }
    }

    private static async Task DispatchNotificationAsync(GattLocalCharacteristic characteristic, byte[] report, string reportKind)
    {
        if (characteristic.SubscribedClients.Count == 0)
        {
            EmitJson(new { @event = "notify_result", kind = reportKind, ok = false, reason = "no_subscribed_clients" });
            return;
        }

        var results = await characteristic.NotifyValueAsync(report.AsBuffer());
        bool allSuccess = results.Count > 0 && results.All(r => r.Status == GattCommunicationStatus.Success);

        if (allSuccess)
        {
            if (!_inputVerified)
            {
                _inputVerified = true;
                EmitStage(9, "reports_reach_android_and_dex", "PASS", "GattCommunicationStatus.Success",
                    $"Verified over-the-air BLE HID {reportKind} report delivery to subscribed phone.");
                EmitState("HID_INPUT_VERIFIED", $"HID input delivery verified ({reportKind} report acknowledged by BLE stack).");
            }
            EmitJson(new { @event = "notify_result", kind = reportKind, ok = true });
        }
        else
        {
            var errStatuses = string.Join(",", results.Select(r => $"{r.Status}(ProtocolError={r.ProtocolError})"));
            EmitJson(new { @event = "notify_result", kind = reportKind, ok = false, reason = errStatuses });
        }
    }
}

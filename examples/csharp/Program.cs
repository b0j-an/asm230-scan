// .NET 6+ console example. Start the service first: asm230scan.exe serve
using System.Net.Http.Json;

var api = new HttpClient { BaseAddress = new Uri("http://127.0.0.1:8230"), Timeout = TimeSpan.FromMinutes(2) };

var status = await api.GetFromJsonAsync<Status>("/status");
Console.WriteLine($"connected={status!.connected} paper={status.paper}");

Console.WriteLine("Insert the document...");
var resp = await api.PostAsync("/scan?wait=60", null);
if (!resp.IsSuccessStatusCode)
{
    var err = await resp.Content.ReadFromJsonAsync<ApiError>();
    Console.WriteLine($"Scan failed ({(int)resp.StatusCode}): {err!.error} - {err.message}");
    return;
}
var jpeg = await resp.Content.ReadAsByteArrayAsync();
await File.WriteAllBytesAsync("page.jpg", jpeg);
Console.WriteLine($"Saved page.jpg {resp.Headers.GetValues("X-Width").First()}x{resp.Headers.GetValues("X-Height").First()}");

record Status(bool connected, string? paper, bool busy);
record ApiError(string error, string message);

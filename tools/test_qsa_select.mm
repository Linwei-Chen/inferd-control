// 直接用发行版 Metal 内核验证两档入选数量、平分时顺序和缓冲区边界。
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <algorithm>
#include <cstdio>
#include <numeric>
#include <vector>

int main(int argc, char** argv) {
  if (argc != 2) return 2;
  @autoreleasepool {
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    NSError* error = nil;
    NSURL* libraryPath = [NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]];
    id<MTLLibrary> library = [device newLibraryWithURL:libraryPath error:&error];
    id<MTLFunction> kernel = [library newFunctionWithName:@"qsa_select_v2"];
    if (!kernel) { NSLog(@"QSA 内核不可用 %@", error); return 3; }
    id<MTLComputePipelineState> pipe = [device newComputePipelineStateWithFunction:kernel error:&error];
    id<MTLCommandQueue> queue = [device newCommandQueue];
    if (!pipe || !queue || pipe.maxTotalThreadsPerThreadgroup < 1024) {
      NSLog(@"不能运行 QSA 内核 %@", error);
      return 4;
    }
    constexpr int groups = 2048, pos = groups * 4 - 1, row = 0;
    std::vector<float> score(groups);
    std::vector<int> host(groups);
    for (int i = 0; i < groups; ++i) score[i] = 1 + (i * 73) % 263;
    std::iota(host.begin(), host.end(), 0);
    std::stable_sort(host.begin(), host.end(), [&](int a, int b) { return score[a] > score[b]; });
    id<MTLBuffer> scores = [device newBufferWithBytes:score.data() length:groups * sizeof(float)
                                             options:MTLResourceStorageModeShared];
    for (int k : {512, 1024}) {
      constexpr int sentinel = -1234;
      std::vector<int> initial(k + 8, sentinel);
      id<MTLBuffer> result = [device newBufferWithBytes:initial.data() length:initial.size() * sizeof(int)
                                               options:MTLResourceStorageModeShared];
      id<MTLCommandBuffer> cb = [queue commandBuffer];
      id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
      struct { int k, ratio, row0, nsc; } args{k, 4, 0, groups};
      [enc setComputePipelineState:pipe];
      [enc setBuffer:scores offset:0 atIndex:0];
      [enc setBytes:&row length:sizeof row atIndex:1];
      [enc setBytes:&pos length:sizeof pos atIndex:2];
      [enc setBuffer:result offset:0 atIndex:3];
      [enc setBytes:&args length:sizeof args atIndex:4];
      [enc dispatchThreadgroups:MTLSizeMake(1, 1, 1) threadsPerThreadgroup:MTLSizeMake(1024, 1, 1)];
      [enc endEncoding];
      [cb commit];
      [cb waitUntilCompleted];
      if (cb.status != MTLCommandBufferStatusCompleted) { NSLog(@"%@", cb.error); return 5; }
      std::vector<int> expected(host.begin(), host.begin() + k);
      std::sort(expected.begin(), expected.end());
      const auto* selected = static_cast<const int*>(result.contents);
      if (!std::equal(expected.begin(), expected.end(), selected) ||
          !std::all_of(selected + k, selected + initial.size(), [](int v) { return v == sentinel; })) return 6;
      std::printf("QSA 预算 %d，已核对 %d 个 Metal 入选块\n", k * 4, k);
    }
  }
}
